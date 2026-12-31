import json
import secrets
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, UploadFile, File, status, Request
from fastapi.responses import Response
from pydantic import BaseModel
from sqlalchemy import func, or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..database import get_db
from ..deps import get_current_user
from ..ip_utils import capture_user_ip
from ..permissions import is_undeletable_account
from .. import community as community_programs
from .. import auth_abuse as abuse
from .. import models, presence, serializers, twofa_email, sudo as sudo_mod
from .. import notification_prefs as notif_prefs
from .. import shop as shop_store
from ..ws_manager import manager, ws_payload
from ..ws_handlers import notify_user, USER_PRESENCE
from ..security import (
    hash_password, verify_password,
    generate_totp_secret, totp_provisioning_uri, verify_totp_code,
    verify_backup_code, consume_backup_code, generate_backup_codes, hash_backup_codes,
    mask_email,
)
from ..config import UPLOAD_DIR
from ..ws_handlers import notify_user

router = APIRouter(prefix="/users", tags=["users"])


class UpdateProfileRequest(BaseModel):
    username: str | None = None
    email: str | None = None
    avatar_url: str | None = None
    custom_status: str | None = None
    status: str | None = None


class ChangePasswordRequest(BaseModel):
    old_password: str
    new_password: str


class TwoFactorCodeRequest(BaseModel):
    code: str


class NotificationSettingsRequest(BaseModel):
    mode: str | None = None
    keywords: list[str] | None = None
    quiet_start: str | None = None
    quiet_end: str | None = None
    push: bool | None = None
    servers: dict[str, dict] | None = None
    channels: dict[str, dict] | None = None
    dms: dict[str, dict] | None = None


def _qr_png_base64(uri: str) -> str:
    """Render an otpauth:// URI as a base64 PNG (empty string if qrcode missing)."""
    try:
        import base64
        import io
        import qrcode
        img = qrcode.make(uri)
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        return base64.b64encode(buf.getvalue()).decode()
    except Exception:
        return ""


def _is_friend(db: Session, a: str, b: str) -> bool:
    lo, hi = (a, b) if a < b else (b, a)
    return db.query(models.Friendship).filter(
        models.Friendship.user_a_id == lo,
        models.Friendship.user_b_id == hi,
    ).first() is not None


def _is_blocked(db: Session, user_id: str, other_id: str) -> bool:
    return db.query(models.Block).filter(
        models.Block.user_id == user_id,
        models.Block.blocked_user_id == other_id,
    ).first() is not None


@router.get("/me")
def get_me(request: Request, user: models.User = Depends(get_current_user),
           db: Session = Depends(get_db)):
    capture_user_ip(db, user, request.headers,
                    request.client.host if request.client else "")
    data = serializers.user_to_dict(user)
    data["badges"] = community_programs.badges_for_user(db, user.id)
    data["shop_cosmetics"] = shop_store.public_cosmetics(db, user.id)
    return data


@router.post("/me/client-ip")
def report_client_ip(request: Request,
                     user: models.User = Depends(get_current_user),
                     db: Session = Depends(get_db)):
    """Refresh the server-observed client IP (legacy route compatibility).

    The route name is kept for older web clients, but any request body is
    ignored.  Addresses come only from the direct peer, or from forwarding
    headers when that peer is a configured trusted proxy.  The browser no
    longer contacts any third-party IP lookup service.
    """
    captured = capture_user_ip(
        db, user, request.headers,
        request.client.host if request.client else "",
    )
    if not captured:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No server-observed IP address available",
        )
    return {
        "success": True,
        "ipv4": user.ipv4 or "",
        "ipv6": user.ipv6 or "",
        "source": user.ip_source or "server",
    }


@router.patch("/me")
async def update_me(
    body: UpdateProfileRequest,
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if body.username is not None and body.username.strip():
        new_name = body.username.strip()
        clash = db.query(models.User).filter(
            func.lower(models.User.username) == new_name.casefold(),
            models.User.id != user.id,
        ).first()
        if clash:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=abuse.GENERIC_ACCOUNT_UPDATE_ERROR,
            )
        user.username = new_name
    if body.email is not None and body.email.strip():
        new_email = abuse.normalize_email(body.email)
        clash = db.query(models.User).filter(
            func.lower(models.User.email) == new_email,
            models.User.id != user.id,
        ).first()
        if clash:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=abuse.GENERIC_ACCOUNT_UPDATE_ERROR,
            )
        user.email = new_email
    if body.avatar_url is not None:
        user.avatar_url = body.avatar_url
    if body.custom_status is not None:
        user.custom_status = body.custom_status
    status_changed = False
    if body.status is not None:
        new_status = presence.normalize_status(body.status)
        status_changed = new_status != user.status
        user.status = new_status
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=abuse.GENERIC_ACCOUNT_UPDATE_ERROR,
        )
    db.refresh(user)
    if status_changed:
        # Let everyone else see the new status (or the manual offline choice)
        # immediately instead of waiting for the next presence event.
        await manager.send_to_users(
            [uid for uid in manager.online_user_ids() if uid != user.id],
            ws_payload(USER_PRESENCE, {"user": serializers.public_user(user)}),
        )
    return serializers.user_to_dict(user)


@router.post("/me/profile/reset")
async def reset_profile(
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Reset profile customisation (avatar, custom status, presence) to defaults.

    Username and email are account identity, not profile decoration, so they
    are intentionally left untouched. This is the "Reset to default" option in
    Settings → Profile.
    """
    old_avatar = user.avatar_url or ""
    status_changed = (user.status or "online") != "online"
    user.avatar_url = ""
    user.custom_status = ""
    user.status = "online"
    db.commit()
    db.refresh(user)

    # Remove the old uploaded avatar so the reset also frees disk space.
    if old_avatar.startswith("/uploads/avatar_"):
        try:
            filename = old_avatar.rsplit("/", 1)[-1]
            candidate = (UPLOAD_DIR / filename).resolve()
            if candidate.parent == UPLOAD_DIR.resolve():
                candidate.unlink(missing_ok=True)
        except OSError:
            pass

    if status_changed:
        await manager.send_to_users(
            [uid for uid in manager.online_user_ids() if uid != user.id],
            ws_payload(USER_PRESENCE, {"user": serializers.public_user(user)}),
        )
    return serializers.user_to_dict(user)


@router.post("/me/password")
async def change_password(
    body: ChangePasswordRequest,
    request: Request,
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    ip = abuse.client_ip(request)
    attempt = abuse.enforce_begin(db, abuse.secret_word_rules(user.id, ip))
    if not verify_password(body.old_password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=abuse.GENERIC_CURRENT_PASSWORD_ERROR,
        )
    user.password_hash = hash_password(body.new_password)
    # Invalidate every access/refresh/2FA token, forget remembered devices,
    # and close any live sockets (this session included).
    user.token_version = int(user.token_version or 0) + 1
    user.sudo_until = None
    user.otp_hash = ""
    user.otp_expires_at = None
    user.otp_attempts = 0
    db.query(models.TrustedDevice).filter(
        models.TrustedDevice.user_id == user.id
    ).delete(synchronize_session=False)
    db.query(models.PasswordResetCode).filter(
        models.PasswordResetCode.user_id == user.id
    ).delete(synchronize_session=False)
    db.commit()
    abuse.enforce_success(db, attempt)
    await manager.close_user(user.id, 4401, "Password changed")
    return {"success": True, "sessions_revoked": True}


# ---------- Two-factor authentication ----------

@router.get("/me/2fa")
def get_2fa_status(user: models.User = Depends(get_current_user)):
    if user.totp_enabled:
        method = "totp"
    elif user.email_2fa_enabled:
        method = "email"
    else:
        method = ""
    return {"enabled": bool(method), "method": method,
            "masked_email": mask_email(user.email) if method == "email" else "",
            "sudo_active": sudo_mod.has_sudo(user),
            "sudo_minutes": sudo_mod.SUDO_WINDOW_MINUTES,
            "sudo_until": sudo_mod.sudo_until_iso(user)}


@router.post("/me/2fa/setup")
def setup_2fa(user: models.User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Generate a fresh TOTP secret (not active until /me/2fa/enable is called)."""
    if user.totp_enabled:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="2FA is already enabled")
    if user.email_2fa_enabled:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Email-code 2FA is already enabled — turn it off first")

    secret = generate_totp_secret()
    user.totp_secret = secret
    db.commit()

    uri = totp_provisioning_uri(secret, user.username)
    return {
        "secret": secret,
        "otpauth_uri": uri,
        "qr_png_base64": _qr_png_base64(uri),
    }


@router.post("/me/2fa/enable")
def enable_2fa(
    body: TwoFactorCodeRequest,
    request: Request,
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if user.totp_enabled:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="2FA is already enabled")
    if not user.totp_secret:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Run setup first")

    ip = abuse.client_ip(request)
    attempt = abuse.enforce_begin(db, abuse.two_factor_rules(user.id, ip))
    if not verify_totp_code(user.totp_secret, body.code):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=abuse.GENERIC_VERIFICATION_ERROR,
        )

    codes = generate_backup_codes()
    user.totp_enabled = True
    user.backup_codes = hash_backup_codes(codes)
    db.commit()
    abuse.enforce_success(db, attempt)
    return {"success": True, "backup_codes": codes}


@router.post("/me/2fa/disable")
def disable_2fa(
    body: TwoFactorCodeRequest,
    request: Request,
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if not user.totp_enabled:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="2FA is not enabled")

    ip = abuse.client_ip(request)
    attempt = abuse.enforce_begin(db, abuse.two_factor_rules(user.id, ip))
    code = (body.code or "").strip()
    verified = verify_totp_code(user.totp_secret, code)
    if not verified:
        idx = verify_backup_code(user.backup_codes, code)
        if idx >= 0:
            verified = True
            user.backup_codes = consume_backup_code(user.backup_codes, idx)
    if not verified:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=abuse.GENERIC_VERIFICATION_ERROR,
        )

    user.totp_enabled = False
    user.totp_secret = ""
    user.backup_codes = "[]"
    db.commit()
    abuse.enforce_success(db, attempt)
    return {"success": True}


# ---------- Two-factor authentication (email codes) ----------

@router.post("/me/2fa/email/start")
def start_email_2fa(request: Request,
                    user: models.User = Depends(get_current_user),
                    db: Session = Depends(get_db)):
    """Send a code to the account email to prove it arrives, then /email/verify enables it."""
    if user.totp_enabled:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Authenticator-app 2FA is already enabled - turn it off first")
    if user.email_2fa_enabled:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Email codes are already enabled")
    if not user.email:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Your account has no email address")
    ip = abuse.client_ip(request)
    abuse.enforce_begin(db, abuse.email_resend_rules(user.id, ip))
    if twofa_email.seconds_since_sent(user) < twofa_email.RESEND_COOLDOWN_SECONDS:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=abuse.GENERIC_RATE_LIMIT,
            headers={"Retry-After": str(twofa_email.RESEND_COOLDOWN_SECONDS)},
        )

    delivered, code = twofa_email.issue_email_code(user, db)
    return {
        "sent": True,
        "masked_email": mask_email(user.email),
        **twofa_email.client_email_challenge_fields(delivered, code),
    }


@router.post("/me/2fa/email/verify")
def verify_email_2fa(
    body: TwoFactorCodeRequest,
    request: Request,
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if user.email_2fa_enabled:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Email codes are already enabled")
    ip = abuse.client_ip(request)
    attempt = abuse.enforce_begin(db, abuse.email_verify_rules(user.id, ip))
    try:
        twofa_email.check_email_code(user, db, body.code)
    except ValueError:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=abuse.GENERIC_VERIFICATION_ERROR,
        )

    user.email_2fa_enabled = True
    db.commit()
    abuse.enforce_success(db, attempt)
    return {"success": True}


@router.post("/me/2fa/email/disable")
def disable_email_2fa(user: models.User = Depends(get_current_user), db: Session = Depends(get_db)):
    if not user.email_2fa_enabled:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Email codes are not enabled")
    user.email_2fa_enabled = False
    user.otp_hash = ""
    user.otp_expires_at = None
    user.otp_sent_at = None
    user.otp_attempts = 0
    db.commit()
    return {"success": True}


# ---------- Locked chats ----------

class LockChatRequest(BaseModel):
    chat_key: str
    locked: bool = True


@router.get("/me/locks")
def my_locks(user: models.User = Depends(get_current_user), db: Session = Depends(get_db)):
    rows = db.query(models.ChatLock).filter(models.ChatLock.user_id == user.id).all()
    return {"locked": [r.chat_key for r in rows]}


@router.post("/me/locks")
def set_lock(
    body: LockChatRequest,
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    key = (body.chat_key or "").strip()
    if not key or (not key.startswith("ch:") and not key.startswith("dm:")):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid chat key")
    existing = db.query(models.ChatLock).filter(
        models.ChatLock.user_id == user.id,
        models.ChatLock.chat_key == key,
    ).first()
    if body.locked:
        if not existing:
            db.add(models.ChatLock(user_id=user.id, chat_key=key))
            db.commit()
    else:
        sudo_mod.require_sudo(user)  # removing a lock must be confirmed
        if existing:
            db.delete(existing)
            db.commit()
    return {"success": True, "locked": body.locked}


# ---------- Notifications (mentions) ----------

def _unread_preview(msg: models.Message | None) -> str:
    if not msg:
        return ""
    text = (msg.content or "").strip().replace("\n", " ")
    if not text and getattr(msg, "attachments", None):
        text = "📎 " + (msg.attachments[0].filename or "attachment")
    return text[:160]


@router.get("/me/unread")
def my_unread(user: models.User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Unread counts plus the inbox list for channels, threads and DMs."""
    channels_out: dict[str, int] = {}
    threads_out: dict[str, int] = {}
    dms_out: dict[str, int] = {}
    items: list[dict] = []

    my_servers = [m[0] for m in db.query(models.ServerMember.server_id).filter(
        models.ServerMember.user_id == user.id
    ).all()]
    channels = db.query(models.Channel).filter(
        models.Channel.server_id.in_(my_servers)
    ).all() if my_servers else []
    chan_by_id = {c.id: c for c in channels}
    server_names = {
        s.id: s.name for s in db.query(models.Server).filter(
            models.Server.id.in_(my_servers)
        ).all()
    } if my_servers else {}
    reads = {r.channel_id: r.read_at for r in db.query(models.ChannelRead).filter(
        models.ChannelRead.user_id == user.id
    ).all()}

    for ch in channels:
        read_at = reads.get(ch.id)
        if not read_at:
            continue
        unread_q = db.query(models.Message).filter(
            models.Message.channel_id == ch.id,
            models.Message.created_at > read_at,
            models.Message.author_id != user.id,
        )
        n = unread_q.count()
        if not n:
            continue
        mention_count = unread_q.filter(
            models.Message.content.ilike(f"%@{user.username}%")
        ).count() if user.username else 0
        last = unread_q.order_by(models.Message.created_at.desc()).first()
        is_thread = ch.type == 4
        if is_thread:
            threads_out[ch.id] = n
        else:
            channels_out[ch.id] = n
        parent = chan_by_id.get(ch.parent_id) if is_thread else None
        items.append({
            "kind": "thread" if is_thread else "channel",
            "id": ch.id,
            "name": ch.name or ("Thread" if is_thread else "channel"),
            "server_id": ch.server_id,
            "server_name": server_names.get(ch.server_id, ""),
            "parent_channel_id": (ch.parent_id or "") if is_thread else "",
            "parent_channel_name": (parent.name if parent else ""),
            "root_message_id": (ch.thread_root_id or "") if is_thread else "",
            "unread_count": n,
            "mention_count": mention_count,
            "last_message": _unread_preview(last),
            "last_message_at": serializers.to_iso(last.created_at) if last else "",
            "last_message_author": (last.author.username if last and last.author else ""),
        })

    dm_ids = [r[0] for r in db.query(models.DMParticipant.dm_id).filter(
        models.DMParticipant.user_id == user.id
    ).all()]
    dms = db.query(models.DM).filter(models.DM.id.in_(dm_ids)).all() if dm_ids else []
    dm_reads = {r.dm_id: r.read_at for r in db.query(models.DMRead).filter(
        models.DMRead.user_id == user.id
    ).all()}
    for dm in dms:
        read_at = dm_reads.get(dm.id)
        if not read_at:
            continue
        unread_q = db.query(models.Message).filter(
            models.Message.dm_id == dm.id,
            models.Message.created_at > read_at,
            models.Message.author_id != user.id,
        )
        n = unread_q.count()
        if not n:
            continue
        mention_count = unread_q.filter(
            models.Message.content.ilike(f"%@{user.username}%")
        ).count() if user.username else 0
        last = unread_q.order_by(models.Message.created_at.desc()).first()
        other = next((p.user for p in dm.participants if p.user and p.user.id != user.id), None)
        name = dm.name or (other.username if other else "Direct message")
        dms_out[dm.id] = n
        items.append({
            "kind": "dm",
            "id": dm.id,
            "name": name,
            "server_id": "",
            "server_name": "",
            "parent_channel_id": "",
            "parent_channel_name": "",
            "root_message_id": "",
            "unread_count": n,
            "mention_count": mention_count,
            "last_message": _unread_preview(last),
            "last_message_at": serializers.to_iso(last.created_at) if last else "",
            "last_message_author": (last.author.username if last and last.author else ""),
        })

    servers_out: dict[str, int] = {}
    for cid, n in {**channels_out, **threads_out}.items():
        ch = chan_by_id.get(cid)
        if ch:
            servers_out[ch.server_id] = servers_out.get(ch.server_id, 0) + n

    items.sort(key=lambda it: it.get("last_message_at") or "", reverse=True)
    return {
        "channels": channels_out,
        "threads": threads_out,
        "dms": dms_out,
        "servers": servers_out,
        "items": items,
    }


@router.post("/me/inbox/read-all")
def mark_inbox_read(
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Mark every channel, thread and DM as read for the current user."""
    now = models.utcnow()
    my_servers = [m[0] for m in db.query(models.ServerMember.server_id).filter(
        models.ServerMember.user_id == user.id
    ).all()]
    channel_ids = [c[0] for c in db.query(models.Channel.id).filter(
        models.Channel.server_id.in_(my_servers)
    ).all()] if my_servers else []
    existing = {r.channel_id: r for r in db.query(models.ChannelRead).filter(
        models.ChannelRead.user_id == user.id
    ).all()}
    for cid in channel_ids:
        row = existing.get(cid)
        if row:
            row.read_at = now
        else:
            db.add(models.ChannelRead(channel_id=cid, user_id=user.id, read_at=now))

    dm_ids = [r[0] for r in db.query(models.DMParticipant.dm_id).filter(
        models.DMParticipant.user_id == user.id
    ).all()]
    existing_dm = {r.dm_id: r for r in db.query(models.DMRead).filter(
        models.DMRead.user_id == user.id
    ).all()}
    for did in dm_ids:
        row = existing_dm.get(did)
        if row:
            row.read_at = now
        else:
            db.add(models.DMRead(dm_id=did, user_id=user.id, read_at=now))
    db.commit()
    return {"success": True}


def _notification_scope_ids(db: Session, user_id: str) -> tuple[set[str], set[str], set[str]]:
    """Return the server/channel/DM ids the user is allowed to configure."""
    server_ids = {
        r[0] for r in db.query(models.ServerMember.server_id).filter(
            models.ServerMember.user_id == user_id
        ).all()
    }
    channel_ids = set()
    if server_ids:
        channel_ids = {
            r[0] for r in db.query(models.Channel.id).filter(
                models.Channel.server_id.in_(server_ids)
            ).all()
        }
    dm_ids = {
        r[0] for r in db.query(models.DMParticipant.dm_id).filter(
            models.DMParticipant.user_id == user_id
        ).all()
    }
    return server_ids, channel_ids, dm_ids


def _notification_settings_payload(db: Session, user: models.User) -> dict:
    prefs = notif_prefs.parse_prefs(user)
    server_ids, _, _ = _notification_scope_ids(db, user.id)
    servers = []
    server_names = {}
    if server_ids:
        rows = db.query(models.Server).filter(
            models.Server.id.in_(server_ids)
        ).order_by(models.Server.name).all()
        for server in rows:
            server_names[server.id] = server.name
            override = (prefs.get("servers") or {}).get(server.id, {})
            servers.append({
                "id": server.id,
                "name": server.name,
                "mode": override.get("mode", ""),
                "keywords": override.get("keywords", []),
            })

    channels = []
    if server_ids:
        rows = db.query(models.Channel).filter(
            models.Channel.server_id.in_(server_ids),
            models.Channel.type.in_((0, 3)),
        ).order_by(models.Channel.position, models.Channel.name).all()
        for channel in rows:
            override = (prefs.get("channels") or {}).get(channel.id, {})
            channels.append({
                "id": channel.id,
                "name": channel.name,
                "server_id": channel.server_id,
                "server_name": server_names.get(channel.server_id, ""),
                "type": channel.type,
                "mode": override.get("mode", ""),
                "keywords": override.get("keywords", []),
            })

    dms = []
    dm_rows = db.query(models.DM).join(
        models.DMParticipant,
        models.DMParticipant.dm_id == models.DM.id,
    ).filter(
        models.DMParticipant.user_id == user.id,
    ).order_by(models.DM.created_at.desc()).all()
    for dm in dm_rows:
        override = (prefs.get("dms") or {}).get(dm.id, {})
        others = [
            p.user.username for p in dm.participants
            if p.user_id != user.id and p.user is not None
        ]
        dms.append({
            "id": dm.id,
            "name": dm.name or ", ".join(others) or "Direct message",
            "mode": override.get("mode", ""),
            "keywords": override.get("keywords", []),
        })

    return {
        "settings": {
            "mode": prefs.get("mode", "all"),
            "keywords": prefs.get("keywords", []),
            "quiet_start": prefs.get("quiet_start", ""),
            "quiet_end": prefs.get("quiet_end", ""),
            "push": bool(prefs.get("push", True)),
        },
        "servers": servers,
        "channels": channels,
        "dms": dms,
    }


@router.get("/me/notification-settings")
def get_notification_settings(
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return _notification_settings_payload(db, user)


@router.put("/me/notification-settings")
def update_notification_settings(
    body: NotificationSettingsRequest,
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    current = notif_prefs.parse_prefs(user)
    raw = dict(current)
    for field in ("mode", "keywords", "quiet_start", "quiet_end", "push"):
        value = getattr(body, field)
        if value is not None:
            raw[field] = value
    for field in ("servers", "channels", "dms"):
        value = getattr(body, field)
        if value is not None:
            raw[field] = value
    clean = notif_prefs.sanitize_prefs(raw)

    server_ids, channel_ids, dm_ids = _notification_scope_ids(db, user.id)
    clean["servers"] = {
        key: value for key, value in clean["servers"].items()
        if key in server_ids
    }
    clean["channels"] = {
        key: value for key, value in clean["channels"].items()
        if key in channel_ids
    }
    clean["dms"] = {
        key: value for key, value in clean["dms"].items()
        if key in dm_ids
    }

    user.notification_prefs = notif_prefs.prefs_json(clean)
    db.commit()
    return _notification_settings_payload(db, user)


@router.get("/me/notifications")
def my_notifications(
    unread_only: bool = False,
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    q = db.query(models.Notification).filter(models.Notification.user_id == user.id)
    if unread_only:
        q = q.filter(models.Notification.read == False)  # noqa: E712
    rows = q.order_by(models.Notification.created_at.desc()).limit(50).all()
    return {"notifications": [
        {
            "id": n.id,
            "type": n.type,
            "title": n.title,
            "body": n.body,
            "read": bool(n.read),
            "data": n.data or "{}",
            "created_at": serializers.to_iso(n.created_at),
        }
        for n in rows
    ]}


@router.post("/me/notifications/read")
def mark_notifications_read(
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    db.query(models.Notification).filter(
        models.Notification.user_id == user.id,
        models.Notification.read == False,  # noqa: E712
    ).update({"read": True})
    db.commit()
    return {"success": True}


@router.post("/me/notifications/{notification_id}/read")
def mark_notification_read(
    notification_id: str,
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    note = db.query(models.Notification).filter(
        models.Notification.id == notification_id,
        models.Notification.user_id == user.id,
    ).first()
    if not note:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Notification not found")
    note.read = True
    db.commit()
    return {"success": True}


# ---------- Self-service export and account deletion ----------

def _export_attachment(attach: models.Attachment) -> dict:
    return {
        "filename": attach.filename,
        "url": attach.url,
        "size": attach.size or 0,
        "content_type": attach.content_type or "",
        "duration": attach.duration or 0,
    }


@router.get("/me/export")
def export_my_data(
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Download a JSON copy of the account's own data.

    Password hashes, TOTP secrets, backup codes, IP history and trusted-device
    tokens are deliberately excluded.
    """
    memberships = db.query(models.ServerMember).filter(
        models.ServerMember.user_id == user.id
    ).all()
    server_ids = [m.server_id for m in memberships]
    servers = db.query(models.Server).filter(
        models.Server.id.in_(server_ids)
    ).all() if server_ids else []
    server_by_id = {s.id: s for s in servers}
    messages = db.query(models.Message).filter(
        models.Message.author_id == user.id
    ).order_by(models.Message.created_at.asc()).all()
    dm_rows = db.query(models.DMParticipant).filter(
        models.DMParticipant.user_id == user.id
    ).all()
    dm_ids = [r.dm_id for r in dm_rows]
    dms = db.query(models.DM).filter(models.DM.id.in_(dm_ids)).all() if dm_ids else []
    dm_participants: dict[str, list[str]] = {}
    if dm_ids:
        rows = db.query(models.DMParticipant.dm_id, models.User.username).join(
            models.User, models.User.id == models.DMParticipant.user_id
        ).filter(models.DMParticipant.dm_id.in_(dm_ids)).all()
        for dm_id, username in rows:
            dm_participants.setdefault(dm_id, []).append(username)
    friend_rows = db.query(models.Friendship).filter(or_(
        models.Friendship.user_a_id == user.id,
        models.Friendship.user_b_id == user.id,
    )).all()
    friend_ids = [
        row.user_b_id if row.user_a_id == user.id else row.user_a_id
        for row in friend_rows
    ]
    friends = db.query(models.User.username).filter(
        models.User.id.in_(friend_ids)
    ).all() if friend_ids else []
    blocked_rows = db.query(models.Block).filter(
        models.Block.user_id == user.id
    ).all()
    blocked_ids = [row.blocked_user_id for row in blocked_rows]
    blocked = db.query(models.User.username).filter(
        models.User.id.in_(blocked_ids)
    ).all() if blocked_ids else []
    badge_rows = db.query(models.UserBadge).filter(
        models.UserBadge.user_id == user.id
    ).all()
    saved_rows = db.query(models.SavedMessage).filter(
        models.SavedMessage.user_id == user.id
    ).order_by(models.SavedMessage.saved_at.asc()).all()
    saved = []
    for row in saved_rows:
        msg = db.query(models.Message).filter(
            models.Message.id == row.message_id
        ).first()
        if msg:
            saved.append({
                "message_id": msg.id,
                "channel_id": msg.channel_id or "",
                "dm_id": msg.dm_id or "",
                "content": msg.content or "",
                "saved_at": serializers.to_iso(row.saved_at),
            })
    notes = db.query(models.Notification).filter(
        models.Notification.user_id == user.id
    ).order_by(models.Notification.created_at.asc()).limit(5000).all()

    data = {
        "exported_at": serializers.to_iso(models.utcnow()),
        "account": {
            "id": user.id,
            "username": user.username,
            "email": user.email or "",
            "avatar_url": user.avatar_url or "",
            "status": user.status or "",
            "custom_status": user.custom_status or "",
            "created_at": serializers.to_iso(user.created_at),
        },
        "notification_preferences": notif_prefs.parse_prefs(user),
        "shop": shop_store.export_for_user(db, user.id),
        "badges": [
            {
                "name": row.badge.name if row.badge else "",
                "source": row.source or "",
                "granted_at": serializers.to_iso(row.created_at),
            }
            for row in badge_rows
        ],
        "servers": [
            {
                "id": server_by_id[m.server_id].id,
                "name": server_by_id[m.server_id].name,
                "role": m.role or "member",
            }
            for m in memberships if m.server_id in server_by_id
        ],
        "messages": [
            {
                "id": msg.id,
                "channel_id": msg.channel_id or "",
                "dm_id": msg.dm_id or "",
                "content": msg.content or "",
                "type": msg.type or "default",
                "created_at": serializers.to_iso(msg.created_at),
                "edited_at": serializers.to_iso(msg.edited_at),
                "forwarded_from": msg.forwarded_from or "",
                "attachments": [_export_attachment(a) for a in msg.attachments],
            }
            for msg in messages
        ],
        "direct_messages": [
            {
                "id": dm.id,
                "name": dm.name or "",
                "is_group": bool(dm.is_group),
                "participants": dm_participants.get(dm.id, []),
            }
            for dm in dms
        ],
        "friends": [row[0] for row in friends],
        "blocked_users": [row[0] for row in blocked],
        "saved_messages": saved,
        "notifications": [
            {
                "type": note.type,
                "title": note.title,
                "body": note.body,
                "read": bool(note.read),
                "created_at": serializers.to_iso(note.created_at),
            }
            for note in notes
        ],
    }
    filename = f"chatapp-export-{user.username}-{datetime.utcnow().strftime('%Y%m%d')}.json"
    return Response(
        content=json.dumps(data, ensure_ascii=False, indent=2),
        media_type="application/json",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


class DeleteAccountRequest(BaseModel):
    password: str
    confirm: str = ""


@router.delete("/me")
def delete_my_account(
    body: DeleteAccountRequest,
    request: Request,
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if is_undeletable_account(user):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                            detail="This account can be deactivated but cannot be deleted")
    ip = abuse.client_ip(request)
    attempt = abuse.enforce_begin(db, abuse.secret_word_rules(user.id, ip))
    if not verify_password(body.password or "", user.password_hash):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED,
                            detail=abuse.GENERIC_CURRENT_PASSWORD_ERROR)
    if (body.confirm or "").strip().upper() != "DELETE":
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                            detail='Type DELETE to confirm')
    from .admin import _purge_user
    _purge_user(db, user)
    abuse.enforce_success(db, attempt)
    return {"success": True}


# ---------- Deactivate account (needs 2FA confirmation) ----------

@router.post("/me/deactivate")
async def deactivate_account(
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    sudo_mod.require_sudo(user)
    user.deactivated = True
    user.token_version = int(user.token_version or 0) + 1
    user.sudo_until = None
    # Remembered devices are meaningless while the account is off: forget them
    # so a reactivated account always confirms 2FA again.
    db.query(models.TrustedDevice).filter(
        models.TrustedDevice.user_id == user.id
    ).delete(synchronize_session=False)
    db.commit()
    await manager.close_user(user.id, 4403, "Account deactivated")
    return {"success": True}


@router.post("/me/avatar")
async def upload_avatar(
    avatar: UploadFile = File(...),
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    from .uploads import validate_upload_bytes
    data = await avatar.read(10 * 1024 * 1024 + 1)
    info = validate_upload_bytes(avatar.filename or "avatar.png", data,
                                 avatar.content_type or "")
    if info.get("inline_kind") != "image":
        raise HTTPException(status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
                            detail="Avatar must be a PNG, JPEG, GIF, WebP or BMP image")
    old_avatar = user.avatar_url or ""
    filename = f"avatar_{user.id}_{secrets.token_hex(12)}{info['suffix']}"
    dest = UPLOAD_DIR / filename
    dest.write_bytes(data)
    user.avatar_url = f"/uploads/{filename}"
    db.commit()
    if old_avatar.startswith("/uploads/avatar_"):
        try:
            old_name = old_avatar.rsplit("/", 1)[-1]
            candidate = (UPLOAD_DIR / old_name).resolve()
            if candidate.parent == UPLOAD_DIR.resolve() and candidate.name != filename:
                candidate.unlink(missing_ok=True)
        except OSError:
            pass
    return {"avatar_url": user.avatar_url}


@router.get("/search")
def search_users(
    q: str = "",
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    query = db.query(models.User).filter(
        models.User.id != user.id,
        models.User.deactivated == False,  # noqa: E712 — hide deactivated accounts
    )
    q = q.strip()
    if q:
        query = query.filter(models.User.username.ilike(f"%{q}%"))
    users = query.limit(25).all()
    return {"users": [serializers.public_user(u) for u in users]}


@router.get("/me/friends")
def my_friends(user: models.User = Depends(get_current_user), db: Session = Depends(get_db)):
    friendships = db.query(models.Friendship).filter(or_(
        models.Friendship.user_a_id == user.id,
        models.Friendship.user_b_id == user.id,
    )).all()
    friend_ids = [
        f.user_b_id if f.user_a_id == user.id else f.user_a_id
        for f in friendships
    ]
    friends = db.query(models.User).filter(models.User.id.in_(friend_ids)).all() if friend_ids else []
    return {"friends": [serializers.public_user(u) for u in friends]}


@router.get("/me/friend-requests")
def my_friend_requests(user: models.User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Pending friend requests in both directions (incoming + outgoing)."""
    incoming = db.query(models.FriendRequest).filter(
        models.FriendRequest.to_user_id == user.id,
        models.FriendRequest.status == "pending",
    ).all()
    outgoing = db.query(models.FriendRequest).filter(
        models.FriendRequest.from_user_id == user.id,
        models.FriendRequest.status == "pending",
    ).all()

    def _pack(req, other_id):
        other = db.query(models.User).filter(models.User.id == other_id).first()
        return {
            "user": serializers.public_user(other) if other else None,
            "user_id": other_id,
            "created_at": serializers.to_iso(req.created_at),
        }

    return {
        "incoming": [_pack(r, r.from_user_id) for r in incoming],
        "outgoing": [_pack(r, r.to_user_id) for r in outgoing],
    }


@router.get("/me/blocked")
def my_blocked(user: models.User = Depends(get_current_user), db: Session = Depends(get_db)):
    blocks = db.query(models.Block).filter(models.Block.user_id == user.id).all()
    ids = [b.blocked_user_id for b in blocks]
    users = db.query(models.User).filter(models.User.id.in_(ids)).all() if ids else []
    return {"users": [serializers.public_user(u) for u in users]}


@router.get("/{user_id}")
def get_user(
    user_id: str,
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    other = db.query(models.User).filter(models.User.id == user_id).first()
    if not other:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
    d = serializers.public_user(other)
    d["is_friend"] = _is_friend(db, user.id, other.id)
    d["is_blocked"] = _is_blocked(db, user.id, other.id)
    d["badges"] = community_programs.badges_for_user(db, other.id)
    d["shop_cosmetics"] = shop_store.public_cosmetics(db, other.id)
    return d


@router.post("/{user_id}/friend-request")
async def send_friend_request(
    user_id: str,
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if user_id == user.id:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Cannot add yourself")
    other = db.query(models.User).filter(models.User.id == user_id).first()
    if not other:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
    if _is_friend(db, user.id, user_id):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Already friends")

    existing = db.query(models.FriendRequest).filter(
        models.FriendRequest.from_user_id == user.id,
        models.FriendRequest.to_user_id == user_id,
    ).first()
    if existing:
        existing.status = "pending"
    else:
        db.add(models.FriendRequest(from_user_id=user.id, to_user_id=user_id))
    db.commit()
    await notify_user(
        db, user_id, "friend_request",
        f"{user.username} sent you a friend request",
        "Open the Friends window to accept or decline.",
        data={"from_user_id": user.id, "from_username": user.username},
    )
    return {"success": True}


@router.post("/{user_id}/friend-request/accept")
async def accept_friend_request(
    user_id: str,
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    req = db.query(models.FriendRequest).filter(
        models.FriendRequest.from_user_id == user_id,
        models.FriendRequest.to_user_id == user.id,
        models.FriendRequest.status == "pending",
    ).first()
    if not req:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No pending friend request")

    req.status = "accepted"
    lo, hi = (user.id, user_id) if user.id < user_id else (user_id, user.id)
    if not db.query(models.Friendship).filter(
        models.Friendship.user_a_id == lo, models.Friendship.user_b_id == hi
    ).first():
        db.add(models.Friendship(user_a_id=lo, user_b_id=hi))
    db.commit()
    await notify_user(
        db, user_id, "friend_accept",
        f"{user.username} accepted your friend request",
        "You are now friends.",
        data={"from_user_id": user.id, "from_username": user.username},
    )
    for badge in community_programs.sync_invite_badges(db, user_id):
        await notify_user(
            db, user_id, "badge",
            f"Badge unlocked: {badge.name}",
            badge.description or "A new invite reward was added to your profile.",
            data={"badge_id": badge.id},
        )
    return {"success": True}


@router.post("/{user_id}/friend-request/reject")
def reject_friend_request(
    user_id: str,
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    req = db.query(models.FriendRequest).filter(
        models.FriendRequest.from_user_id == user_id,
        models.FriendRequest.to_user_id == user.id,
    ).first()
    if not req:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No friend request found")
    req.status = "rejected"
    db.commit()
    return {"success": True}


@router.delete("/{user_id}/friend")
def remove_friend(
    user_id: str,
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    lo, hi = (user.id, user_id) if user.id < user_id else (user_id, user.id)
    db.query(models.Friendship).filter(
        models.Friendship.user_a_id == lo, models.Friendship.user_b_id == hi
    ).delete()
    db.commit()
    return {"success": True}


@router.post("/{user_id}/block")
def block_user(
    user_id: str,
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if not db.query(models.Block).filter(
        models.Block.user_id == user.id,
        models.Block.blocked_user_id == user_id,
    ).first():
        db.add(models.Block(user_id=user.id, blocked_user_id=user_id))
    db.commit()
    return {"success": True}


@router.delete("/{user_id}/block")
def unblock_user(
    user_id: str,
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    db.query(models.Block).filter(
        models.Block.user_id == user.id,
        models.Block.blocked_user_id == user_id,
    ).delete()
    db.commit()
    return {"success": True}


@router.get("/{user_id}/servers")
def user_servers(
    user_id: str,
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    memberships = db.query(models.ServerMember.server_id).filter(
        models.ServerMember.user_id == user_id
    ).all()
    ids = [m[0] for m in memberships]
    servers = db.query(models.Server).filter(models.Server.id.in_(ids)).all() if ids else []
    return {"servers": [serializers.server_to_dict(s, db, user.id) for s in servers]}
