import json
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Request, UploadFile, File, status
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ..database import get_db
from ..deps import get_current_user
from ..ip_utils import extract_ips
from ..permissions import is_superadmin
from ..config import JOIN_RATE_LIMIT, JOIN_RATE_WINDOW_SECONDS, UPLOAD_DIR
from .. import automod, models, serializers, moderation, shop as shop_store, voice_rooms
from ..ws_manager import manager, ws_payload
from ..ws_handlers import notify_user

router = APIRouter(prefix="/servers", tags=["servers"])

SERVER_MEMBER_REMOVE = 308


def _member_role(db: Session, server_id: str, user_id: str) -> str:
    m = db.query(models.ServerMember).filter(
        models.ServerMember.server_id == server_id,
        models.ServerMember.user_id == user_id,
    ).first()
    return m.role if m else ""


def _require_moderator(db: Session, server: models.Server, user: models.User) -> str:
    """Return the actor's moderating role or raise 403.

    Owners can do anything; members with role "admin" (moderators) can kick/ban
    regular members but not the owner or other moderators.
    """
    if is_superadmin(user):
        return "owner"  # global admins act as owners on every server
    if server.owner_id == user.id:
        return "owner"
    if _member_role(db, server.id, user.id) == "admin":
        return "admin"
    raise HTTPException(status_code=status.HTTP_403_FORBIDDEN,
                        detail="Only the owner or moderators can do that")


def _check_target(db: Session, server: models.Server, actor_role: str, target_id: str,
                  actor: models.User | None = None):
    """Moderators cannot act on the owner or on other moderators."""
    if is_superadmin(actor):
        return  # global admins can moderate anyone, including the owner
    if target_id == server.owner_id:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                            detail="The owner cannot be moderated")
    if actor_role != "owner" and _member_role(db, server.id, target_id) == "admin":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN,
                            detail="Only the owner can moderate another moderator")


async def _announce_member_removed(db: Session, server_id: str, user_id: str,
                                   reason: str = ""):
    """Tell remaining members (and the removed user) that a member is out."""
    member_ids = [m[0] for m in db.query(models.ServerMember.user_id).filter(
        models.ServerMember.server_id == server_id
    ).all()]
    server = db.query(models.Server).filter(models.Server.id == server_id).first()
    payload = {
        "server_id": server_id,
        "user_id": user_id,
    }
    if reason:
        payload["reason"] = reason
    if server:
        payload["server_name"] = server.name
    await manager.send_to_users(member_ids + [user_id],
                                ws_payload(SERVER_MEMBER_REMOVE, payload))


class CreateServerRequest(BaseModel):
    name: str
    description: str | None = ""
    icon_url: str | None = ""


class UpdateServerRequest(BaseModel):
    name: str | None = None
    description: str | None = None
    icon_url: str | None = None


class JoinServerRequest(BaseModel):
    invite_code: str


class CreateInviteRequest(BaseModel):
    max_uses: int = 0            # 0 = unlimited
    max_age_minutes: int = 0     # 0 = never expires
    max_age: int | None = None   # same thing under the older client's name


class MuteMemberRequest(BaseModel):
    minutes: int = 10
    reason: str = ""


MAX_INVITE_AGE_MINUTES = 30 * 24 * 60  # cap: 30 days
MAX_INVITE_USES = 1000

_JOIN_LOCK = threading.Lock()
_JOIN_RECENT: dict[str, list[float]] = {}


def _client_address(request: Request) -> str:
    peer = request.client.host if request.client else ""
    ipv4, ipv6 = extract_ips(request.headers, peer)
    return (ipv4 or ipv6 or peer or "unknown")[:128]


def _join_allowed(request: Request) -> bool:
    """Anti-raid throttle: cap new server joins per client address."""
    if JOIN_RATE_LIMIT <= 0 or JOIN_RATE_WINDOW_SECONDS <= 0:
        return True
    key = _client_address(request)
    now = time.monotonic()
    with _JOIN_LOCK:
        recent = [t for t in _JOIN_RECENT.get(key, [])
                  if now - t <= JOIN_RATE_WINDOW_SECONDS]
        if len(recent) >= JOIN_RATE_LIMIT:
            _JOIN_RECENT[key] = recent
            return False
        recent.append(now)
        _JOIN_RECENT[key] = recent
        if len(_JOIN_RECENT) > 5000:
            for item_key, values in list(_JOIN_RECENT.items()):
                if not values or now - values[-1] > JOIN_RATE_WINDOW_SECONDS * 4:
                    _JOIN_RECENT.pop(item_key, None)
        return True


class AutomodRequest(BaseModel):
    enabled: bool = False
    blocked_words: list[str] = []
    block_links: bool = False
    max_mentions: int = 0
    spam_limit: int = 0
    spam_window_seconds: int = 10


class CreateChannelRequest(BaseModel):
    name: str
    type: int = 0
    topic: str | None = ""
    parent_id: str | None = ""


class ReorderChannelsRequest(BaseModel):
    channel_ids: list[str]


def _require_member(db: Session, server_id: str, user_id: str) -> models.ServerMember:
    member = db.query(models.ServerMember).filter(
        models.ServerMember.server_id == server_id,
        models.ServerMember.user_id == user_id,
    ).first()
    if not member:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not a member of this server")
    return member


def _new_invite_code(db: Session) -> str:
    while True:
        code = uuid.uuid4().hex[:8]
        taken = db.query(models.ServerInvite).filter(models.ServerInvite.code == code).first()
        legacy = db.query(models.Server).filter(models.Server.invite_code == code).first()
        if not taken and not legacy:
            return code


def _invite_expired(invite: models.ServerInvite) -> bool:
    expires = invite.expires_at
    if expires and expires.tzinfo is None:
        expires = expires.replace(tzinfo=timezone.utc)
    return bool(expires) and datetime.now(timezone.utc) > expires


def _invite_to_dict(invite: models.ServerInvite, usernames: dict | None = None) -> dict:
    return {
        "code": invite.code,
        "permanent": False,
        "created_by": invite.created_by,
        "created_by_username": (usernames or {}).get(invite.created_by, ""),
        "created_at": serializers.to_iso(invite.created_at),
        "expires_at": serializers.to_iso(invite.expires_at),
        "max_uses": invite.max_uses or 0,
        "uses": invite.uses or 0,
        "expired": _invite_expired(invite),
        "used_up": bool(invite.max_uses) and (invite.uses or 0) >= invite.max_uses,
    }


@router.get("")
def list_servers(user: models.User = Depends(get_current_user), db: Session = Depends(get_db)):
    memberships = db.query(models.ServerMember.server_id).filter(
        models.ServerMember.user_id == user.id
    ).all()
    ids = [m[0] for m in memberships]
    servers = db.query(models.Server).filter(models.Server.id.in_(ids)).all() if ids else []
    return {"servers": [serializers.server_to_dict(s, db, user.id) for s in servers]}


@router.post("")
def create_server(
    body: CreateServerRequest,
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    server = models.Server(
        name=body.name.strip() or "New Server",
        description=body.description or "",
        icon_url=body.icon_url or "",
        owner_id=user.id,
    )
    db.add(server)
    db.flush()
    db.add(models.ServerMember(server_id=server.id, user_id=user.id, role="owner"))
    db.add(models.Channel(server_id=server.id, name="general", type=0, position=0))
    db.commit()
    db.refresh(server)
    return serializers.server_to_dict(server, db, user.id)


@router.post("/join")
def join_server(
    body: JoinServerRequest,
    request: Request,
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    code = (body.invite_code or "").strip()
    server = db.query(models.Server).filter(models.Server.invite_code == code).first()
    invite = None
    if not server:
        invite = db.query(models.ServerInvite).filter(models.ServerInvite.code == code).first()
        if invite:
            server = db.query(models.Server).filter(models.Server.id == invite.server_id).first()
    if not server:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Invalid invite code")

    if invite is not None:
        if _invite_expired(invite):
            raise HTTPException(status_code=status.HTTP_410_GONE, detail="This invite has expired")
        if invite.max_uses and (invite.uses or 0) >= invite.max_uses:
            raise HTTPException(status_code=status.HTTP_410_GONE, detail="This invite has reached its use limit")

    banned = db.query(models.ServerBan).filter(
        models.ServerBan.server_id == server.id,
        models.ServerBan.user_id == user.id,
    ).first()
    if banned:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="You are banned from this server")

    exists = db.query(models.ServerMember).filter(
        models.ServerMember.server_id == server.id,
        models.ServerMember.user_id == user.id,
    ).first()
    if not exists:
        if not _join_allowed(request):
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Too many server joins from this address. Please wait a minute.",
                headers={"Retry-After": str(max(1, JOIN_RATE_WINDOW_SECONDS))},
            )
        db.add(models.ServerMember(server_id=server.id, user_id=user.id))
        if invite is not None:
            invite.uses = (invite.uses or 0) + 1
        db.commit()
    return serializers.server_to_dict(server, db, user.id)


@router.get("/{server_id}")
def get_server(
    server_id: str,
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    server = db.query(models.Server).filter(models.Server.id == server_id).first()
    if not server:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Server not found")
    return serializers.server_to_dict(server, db, user.id)


@router.patch("/{server_id}")
def update_server(
    server_id: str,
    body: UpdateServerRequest,
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    server = db.query(models.Server).filter(models.Server.id == server_id).first()
    if not server:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Server not found")
    if server.owner_id != user.id and not is_superadmin(user):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Only the owner can update the server")

    if body.name is not None and body.name.strip():
        server.name = body.name.strip()
    if body.description is not None:
        server.description = body.description
    if body.icon_url is not None:
        server.icon_url = body.icon_url
    db.commit()
    db.refresh(server)
    return serializers.server_to_dict(server, db, user.id)


@router.patch("/{server_id}/automod")
def update_automod(
    server_id: str,
    body: AutomodRequest,
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Owner/moderator: update the simple auto-mod rules for this server."""
    server = db.query(models.Server).filter(models.Server.id == server_id).first()
    if not server:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Server not found")
    _require_moderator(db, server, user)
    clean = automod.sanitize(body.model_dump())
    server.automod = json.dumps(clean, separators=(",", ":"))
    db.commit()
    db.refresh(server)
    return {"success": True, "automod": clean}


@router.post("/{server_id}/icon")
async def upload_server_icon(
    server_id: str,
    icon: UploadFile = File(...),
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Owner only: upload a server icon (png/jpg etc.)."""
    server = db.query(models.Server).filter(models.Server.id == server_id).first()
    if not server:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Server not found")
    if server.owner_id != user.id and not is_superadmin(user):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Only the owner can update the server")
    from .uploads import validate_upload_bytes
    import secrets as _secrets
    data = await icon.read(4 * 1024 * 1024 + 1)
    if len(data) > 4 * 1024 * 1024:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Icon is too large (max 4 MB)")
    info = validate_upload_bytes(icon.filename or "icon.png", data,
                                 icon.content_type or "",
                                 max_bytes=4 * 1024 * 1024)
    if info.get("inline_kind") != "image":
        raise HTTPException(status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
                            detail="Icon must be a PNG, JPEG, GIF, WebP or BMP image")
    filename = f"server_{server_id}_{_secrets.token_hex(12)}{info['suffix']}"
    (UPLOAD_DIR / filename).write_bytes(data)
    old_icon = server.icon_url or ""
    server.icon_url = f"/uploads/{filename}"
    db.commit()
    db.refresh(server)
    if old_icon.startswith("/uploads/server_") and old_icon != server.icon_url:
        try:
            old_name = old_icon.rsplit("/", 1)[-1]
            candidate = (UPLOAD_DIR / old_name).resolve()
            if candidate.parent == UPLOAD_DIR.resolve() and candidate.name != filename:
                candidate.unlink(missing_ok=True)
        except OSError:
            pass
    return serializers.server_to_dict(server, db, user.id)


@router.delete("/{server_id}")
async def delete_server(
    server_id: str,
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    server = db.query(models.Server).filter(models.Server.id == server_id).first()
    if not server:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Server not found")
    if server.owner_id != user.id and not is_superadmin(user):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Only the owner can delete the server")
    await voice_rooms.clear_server(server_id, reason="server_deleted")
    db.delete(server)
    db.commit()
    return {"success": True}


@router.post("/{server_id}/leave")
async def leave_server(
    server_id: str,
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    _require_member(db, server_id, user.id)
    db.query(models.ServerMember).filter(
        models.ServerMember.server_id == server_id,
        models.ServerMember.user_id == user.id,
    ).delete()
    db.commit()
    await voice_rooms.leave_all(user.id, reason="left_server", notify_self=True)
    return {"success": True}


@router.get("/{server_id}/members")
def list_members(
    server_id: str,
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    _require_member(db, server_id, user.id)
    server = db.query(models.Server).filter(models.Server.id == server_id).first()
    members = db.query(models.ServerMember).filter(
        models.ServerMember.server_id == server_id
    ).all()
    cosmetics = shop_store.public_cosmetics_map(db, [m.user_id for m in members])
    result = []
    for m in members:
        if m.user:
            d = serializers.public_user(m.user)
            d["shop_cosmetics"] = cosmetics.get(
                m.user_id, {"plus": False, "frame": "", "accessory": ""}
            )
            d["role"] = m.role
            if is_superadmin(m.user):
                d["superadmin"] = True
                if server and m.user_id != server.owner_id:
                    # Global admins appear as moderators on every server so
                    # the desktop client offers its management UI there.
                    d["role"] = "admin"
            until = moderation.active_mute_until(m)
            d["muted_until"] = serializers.to_iso(until) if until else ""
            d["mute_reason"] = (m.mute_reason or "") if until else ""
            d["muted_by"] = (m.muted_by or "") if until else ""
            result.append(d)
    return {"members": result}


@router.delete("/{server_id}/members/{user_id}")
async def kick_member(
    server_id: str,
    user_id: str,
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    server = db.query(models.Server).filter(models.Server.id == server_id).first()
    if not server:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Server not found")
    actor_role = _require_moderator(db, server, user)
    _check_target(db, server, actor_role, user_id, actor=user)
    db.query(models.ServerMember).filter(
        models.ServerMember.server_id == server_id,
        models.ServerMember.user_id == user_id,
    ).delete()
    db.commit()
    await voice_rooms.leave_all(user_id, reason="kicked", notify_self=True)
    await _announce_member_removed(db, server_id, user_id, reason="kick")
    return {"success": True}


@router.post("/{server_id}/ban/{user_id}")
async def ban_member(
    server_id: str,
    user_id: str,
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    server = db.query(models.Server).filter(models.Server.id == server_id).first()
    if not server:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Server not found")
    actor_role = _require_moderator(db, server, user)
    _check_target(db, server, actor_role, user_id, actor=user)

    existing = db.query(models.ServerBan).filter(
        models.ServerBan.server_id == server_id,
        models.ServerBan.user_id == user_id,
    ).first()
    if not existing:
        db.add(models.ServerBan(server_id=server_id, user_id=user_id, banned_by=user.id))
    db.query(models.ServerMember).filter(
        models.ServerMember.server_id == server_id,
        models.ServerMember.user_id == user_id,
    ).delete()
    db.commit()
    await voice_rooms.leave_all(user_id, reason="banned", notify_self=True)
    await _announce_member_removed(db, server_id, user_id, reason="ban")
    return {"success": True}


@router.delete("/{server_id}/ban/{user_id}")
def unban_member(
    server_id: str,
    user_id: str,
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    server = db.query(models.Server).filter(models.Server.id == server_id).first()
    if not server:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Server not found")
    _require_moderator(db, server, user)
    db.query(models.ServerBan).filter(
        models.ServerBan.server_id == server_id,
        models.ServerBan.user_id == user_id,
    ).delete()
    db.commit()
    return {"success": True}


@router.post("/{server_id}/mute/{user_id}")
async def mute_member(
    server_id: str,
    user_id: str,
    body: MuteMemberRequest | None = None,
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Mute a member for a limited time. Owners and moderators can mute."""
    server = db.query(models.Server).filter(models.Server.id == server_id).first()
    if not server:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Server not found")
    actor_role = _require_moderator(db, server, user)
    _check_target(db, server, actor_role, user_id, actor=user)
    member = db.query(models.ServerMember).filter(
        models.ServerMember.server_id == server_id,
        models.ServerMember.user_id == user_id,
    ).first()
    if not member:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND,
                            detail="That user is not a member")
    minutes = max(1, min(int((body.minutes if body else 10) or 10),
                         moderation.MAX_MUTE_MINUTES))
    reason = (body.reason if body else "").strip()[:255]
    until = moderation.set_member_mute(member, minutes, reason, user.username)
    db.commit()
    await moderation.announce_member_update(server_id, user_id, member, db)
    await notify_user(
        db, user_id, "moderation",
        f"You are muted in {server.name}",
        f"Muted until {until.strftime('%Y-%m-%d %H:%M UTC')}" + (f" — {reason}" if reason else ""),
        data={"server_id": server_id},
    )
    return {"success": True, "muted_until": serializers.to_iso(until)}


@router.delete("/{server_id}/mute/{user_id}")
async def unmute_member(
    server_id: str,
    user_id: str,
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    server = db.query(models.Server).filter(models.Server.id == server_id).first()
    if not server:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Server not found")
    actor_role = _require_moderator(db, server, user)
    _check_target(db, server, actor_role, user_id, actor=user)
    member = db.query(models.ServerMember).filter(
        models.ServerMember.server_id == server_id,
        models.ServerMember.user_id == user_id,
    ).first()
    if not member:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND,
                            detail="That user is not a member")
    moderation.clear_member_mute(member)
    db.commit()
    await moderation.announce_member_update(server_id, user_id, member, db)
    await notify_user(
        db, user_id, "moderation",
        f"You are unmuted in {server.name}",
        "You can send messages again.",
        data={"server_id": server_id},
    )
    return {"success": True}


@router.get("/{server_id}/bans")
def list_bans(
    server_id: str,
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    server = db.query(models.Server).filter(models.Server.id == server_id).first()
    if not server:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Server not found")
    _require_moderator(db, server, user)
    bans = db.query(models.ServerBan).filter(models.ServerBan.server_id == server_id).all()
    users = {u.id: u for u in db.query(models.User).filter(
        models.User.id.in_([b.user_id for b in bans])
    ).all()} if bans else {}
    return {"bans": [
        {"user": serializers.public_user(users[b.user_id]) if b.user_id in users else None,
         "user_id": b.user_id,
         "created_at": serializers.to_iso(b.created_at)}
        for b in bans
    ]}


@router.post("/{server_id}/mods/{user_id}")
async def promote_moderator(
    server_id: str,
    user_id: str,
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Owner only: give a member the moderator role (can kick/ban members)."""
    server = db.query(models.Server).filter(models.Server.id == server_id).first()
    if not server:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Server not found")
    if server.owner_id != user.id and not is_superadmin(user):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Only the owner can manage moderators")
    if user_id == server.owner_id:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="The owner is always a moderator")
    member = db.query(models.ServerMember).filter(
        models.ServerMember.server_id == server_id,
        models.ServerMember.user_id == user_id,
    ).first()
    if not member:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="That user is not a member")
    member.role = "admin"
    db.commit()
    await notify_user(
        db, user_id, "mod",
        f"You are now a moderator of {server.name}",
        "You can kick and ban members from the member list.",
        data={"server_id": server_id},
    )
    return {"success": True}


@router.delete("/{server_id}/mods/{user_id}")
async def demote_moderator(
    server_id: str,
    user_id: str,
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Owner only: take the moderator role back from a member."""
    server = db.query(models.Server).filter(models.Server.id == server_id).first()
    if not server:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Server not found")
    if server.owner_id != user.id and not is_superadmin(user):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Only the owner can manage moderators")
    member = db.query(models.ServerMember).filter(
        models.ServerMember.server_id == server_id,
        models.ServerMember.user_id == user_id,
    ).first()
    if not member:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="That user is not a member")
    member.role = "member"
    db.commit()
    return {"success": True}


@router.post("/{server_id}/invites")
def create_invite(
    server_id: str,
    body: CreateInviteRequest | None = None,
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Create a fresh invite (any member). Optional expiry + use limit."""
    server = db.query(models.Server).filter(models.Server.id == server_id).first()
    if not server:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Server not found")
    _require_member(db, server_id, user.id)

    minutes = (body.max_age_minutes or body.max_age or 0) if body else 0
    minutes = max(0, min(int(minutes), MAX_INVITE_AGE_MINUTES))
    max_uses = max(0, min(int(body.max_uses), MAX_INVITE_USES)) if body else 0

    invite = models.ServerInvite(
        server_id=server.id,
        code=_new_invite_code(db),
        created_by=user.id,
        expires_at=models.utcnow() + timedelta(minutes=minutes) if minutes else None,
        max_uses=max_uses,
    )
    db.add(invite)
    db.commit()
    db.refresh(invite)
    result = _invite_to_dict(invite, {user.id: user.username})
    result["invite_code"] = invite.code  # older clients read this key
    return result


@router.get("/{server_id}/invites")
def list_invites(
    server_id: str,
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """All codes for this server: the permanent one first, then the extras."""
    server = db.query(models.Server).filter(models.Server.id == server_id).first()
    if not server:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Server not found")
    _require_member(db, server_id, user.id)

    rows = db.query(models.ServerInvite).filter(
        models.ServerInvite.server_id == server.id
    ).order_by(models.ServerInvite.created_at.desc()).all()

    creator_ids = {r.created_by for r in rows} | {server.owner_id}
    creators = db.query(models.User).filter(models.User.id.in_(creator_ids)).all()
    usernames = {u.id: u.username for u in creators}

    invites = [{
        "code": server.invite_code,
        "permanent": True,
        "created_by": server.owner_id,
        "created_by_username": usernames.get(server.owner_id, ""),
        "created_at": serializers.to_iso(server.created_at),
        "expires_at": None,
        "max_uses": 0,
        "uses": 0,
        "expired": False,
        "used_up": False,
    }]
    invites += [_invite_to_dict(r, usernames) for r in rows]
    return {"invites": invites}


@router.delete("/{server_id}/invites/{code}")
def revoke_invite(
    server_id: str,
    code: str,
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Revoke an extra invite. Creators can revoke their own; owner/admins any."""
    server = db.query(models.Server).filter(models.Server.id == server_id).first()
    if not server:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Server not found")
    member = _require_member(db, server_id, user.id)

    invite = db.query(models.ServerInvite).filter(
        models.ServerInvite.server_id == server_id,
        models.ServerInvite.code == code,
    ).first()
    if not invite:
        if code == server.invite_code:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                                detail="The permanent invite code can't be revoked")
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Invite not found")

    if invite.created_by != user.id and member.role not in ("owner", "admin") and not is_superadmin(user):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN,
                            detail="You can only revoke your own invites")
    db.delete(invite)
    db.commit()
    return {"success": True}


@router.get("/{server_id}/channels")
def list_channels(
    server_id: str,
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    channels = db.query(models.Channel).filter(
        models.Channel.server_id == server_id,
        models.Channel.type != 4,
    ).order_by(models.Channel.position).all()
    return {"channels": [serializers.channel_to_dict(c) for c in channels]}


@router.post("/{server_id}/channels")
async def create_channel(
    server_id: str,
    body: CreateChannelRequest,
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    _require_member(db, server_id, user.id)
    if body.type == 4:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                            detail="Threads are created from a message")
    channel = models.Channel(
        server_id=server_id,
        name=body.name.strip().lower().replace(" ", "-") or "new-channel",
        type=body.type,
        topic=body.topic or "",
        parent_id=body.parent_id or "",
        position=db.query(models.Channel).filter(models.Channel.server_id == server_id).count(),
    )
    db.add(channel)
    db.commit()
    db.refresh(channel)
    channel_d = serializers.channel_to_dict(channel)
    member_ids = [
        r[0] for r in db.query(models.ServerMember.user_id)
        .filter(models.ServerMember.server_id == server_id).all()
    ]
    if member_ids:
        await manager.send_to_users(
            member_ids, ws_payload(401, channel_d), exclude=user.id
        )
    return channel_d


@router.get("/{server_id}/voice-rooms")
def list_voice_rooms(
    server_id: str,
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    _require_member(db, server_id, user.id)
    return {"rooms": voice_rooms.voice_hub.snapshot_for_server(server_id)}


@router.post("/{server_id}/channels/reorder")
def reorder_channels(
    server_id: str,
    body: ReorderChannelsRequest,
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    _require_member(db, server_id, user.id)
    for position, channel_id in enumerate(body.channel_ids):
        db.query(models.Channel).filter(
            models.Channel.id == channel_id,
            models.Channel.server_id == server_id,
        ).update({"position": position})
    db.commit()
    return {"success": True}
