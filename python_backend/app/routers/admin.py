"""Global admin panel endpoints (superadmins only - default: net_fix).

Powers the Admin tab in the web client:
- dashboard stats
- user management (list / deactivate / reactivate / delete)
- server management (list / rename / delete)
- global message search + moderation delete
- remembered-device overview + revoke
- broadcast notifications to every account
- global Admin-panel roles (create / edit / delete / grant / revoke)
"""
import json
import os
import re
import shutil
import sqlite3
import tempfile
import zipfile
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Response, status
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy import func, or_
from sqlalchemy.orm import Session
from starlette.background import BackgroundTask

from ..config import BASE_DIR, UPLOAD_DIR, LOGIN_CODE_TTL_MINUTES
from ..database import get_db
from ..deps import get_current_user
from ..permissions import (
    ROLE_PERMISSIONS, has_permission, is_admin_user, is_developer, is_superadmin,
    is_undeletable_account, user_permissions, user_roles,
)
from ..security import generate_login_code, hash_login_code
from .. import community as community_programs
from .. import models, moderation, presence, serializers
from .. import shop as shop_store
from .. import cutscenes as cutscene_lib
from .. import stories as story_lib
from .. import events as live_events
from ..ws_manager import manager, ws_payload
from ..ws_handlers import notify_user

router = APIRouter(prefix="/admin", tags=["admin"])

SERVER_MEMBER_REMOVE = 308
MESSAGE_DELETE = 502


def require_superadmin(user: models.User = Depends(get_current_user)) -> models.User:
    if not is_superadmin(user):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Admins only")
    return user


def require_admin(user: models.User = Depends(get_current_user),
                  db: Session = Depends(get_db)) -> models.User:
    """Any account allowed to open the Admin panel (superadmin or role holder)."""
    if not is_admin_user(db, user):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Admins only")
    return user


def require_cap(permission: str):
    """Dependency factory: require one admin-panel capability."""
    def _dependency(user: models.User = Depends(get_current_user),
                    db: Session = Depends(get_db)) -> models.User:
        if not has_permission(db, user, permission):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Your role does not include the '{permission}' permission",
            )
        return user
    return _dependency


def _user_or_404(db: Session, user_id: str) -> models.User:
    target = db.query(models.User).filter(models.User.id == user_id).first()
    if not target:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
    return target


def _server_or_404(db: Session, server_id: str) -> models.Server:
    server = db.query(models.Server).filter(models.Server.id == server_id).first()
    if not server:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Server not found")
    return server


def _delete_rows(db: Session, model, condition) -> int:
    return db.query(model).filter(condition).delete(synchronize_session=False)


def _audit(db: Session, admin: models.User, action: str, target: str = "", detail: str = ""):
    """Record an action in the admin audit log."""
    db.add(models.AdminAction(
        admin_id=admin.id,
        admin_username=admin.username,
        action=action[:64],
        target=(target or "")[:160],
        detail=(detail or "")[:512],
    ))
    db.commit()


def _purge_server(db: Session, server: models.Server):
    """Delete a server and everything inside it (channels, messages, members...)."""
    channel_ids = [r[0] for r in db.query(models.Channel.id).filter(
        models.Channel.server_id == server.id).all()]
    if channel_ids:
        msg_ids = [r[0] for r in db.query(models.Message.id).filter(
            models.Message.channel_id.in_(channel_ids)).all()]
        if msg_ids:
            _delete_rows(db, models.Attachment, models.Attachment.message_id.in_(msg_ids))
            _delete_rows(db, models.Reaction, models.Reaction.message_id.in_(msg_ids))
            _delete_rows(db, models.SavedMessage, models.SavedMessage.message_id.in_(msg_ids))
            _delete_rows(db, models.E2EEMessageEnvelope, models.E2EEMessageEnvelope.message_id.in_(msg_ids))
            _delete_rows(db, models.Message, models.Message.id.in_(msg_ids))
        _delete_rows(db, models.ChannelRead, models.ChannelRead.channel_id.in_(channel_ids))
    bot_ids = [r[0] for r in db.query(models.Bot.id).filter(
        models.Bot.server_id == server.id).all()]
    if bot_ids:
        _delete_rows(db, models.BotRunLog,
                     models.BotRunLog.bot_id.in_(bot_ids))
        _delete_rows(db, models.Bot, models.Bot.id.in_(bot_ids))
    _delete_rows(db, models.ServerInvite, models.ServerInvite.server_id == server.id)
    _delete_rows(db, models.ServerBan, models.ServerBan.server_id == server.id)
    _delete_rows(db, models.ServerMember, models.ServerMember.server_id == server.id)
    _delete_rows(db, models.Channel, models.Channel.server_id == server.id)
    db.delete(server)


def _purge_user(db: Session, target: models.User):
    """Delete an account and every trace of it (messages, DMs, owned servers...)."""
    if is_undeletable_account(target):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="This account can be deactivated but cannot be deleted")
    uid = target.id

    owned = db.query(models.Server).filter(models.Server.owner_id == uid).all()
    for s in owned:
        if getattr(s, "is_public", False):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="This account owns the public room - delete or transfer it first")
    for s in owned:
        _purge_server(db, s)

    # Messages this account ever wrote (outside the servers just removed).
    msg_ids = [r[0] for r in db.query(models.Message.id).filter(
        models.Message.author_id == uid).all()]
    if msg_ids:
        _delete_rows(db, models.Attachment, models.Attachment.message_id.in_(msg_ids))
        _delete_rows(db, models.Reaction, models.Reaction.message_id.in_(msg_ids))
        _delete_rows(db, models.SavedMessage, models.SavedMessage.message_id.in_(msg_ids))
        _delete_rows(db, models.E2EEMessageEnvelope, models.E2EEMessageEnvelope.message_id.in_(msg_ids))
        _delete_rows(db, models.Message, models.Message.id.in_(msg_ids))

    # DMs this account is in: 1:1 / two-person DMs die with it, groups stay.
    dm_ids = [r[0] for r in db.query(models.DMParticipant.dm_id).filter(
        models.DMParticipant.user_id == uid).all()]
    doomed_dms = []
    for dm_id in dm_ids:
        remaining = db.query(models.DMParticipant).filter(
            models.DMParticipant.dm_id == dm_id,
            models.DMParticipant.user_id != uid,
        ).count()
        if remaining < 2:
            doomed_dms.append(dm_id)
    if doomed_dms:
        dmsg_ids = [r[0] for r in db.query(models.Message.id).filter(
            models.Message.dm_id.in_(doomed_dms)).all()]
        if dmsg_ids:
            _delete_rows(db, models.Attachment, models.Attachment.message_id.in_(dmsg_ids))
            _delete_rows(db, models.Reaction, models.Reaction.message_id.in_(dmsg_ids))
            _delete_rows(db, models.SavedMessage, models.SavedMessage.message_id.in_(dmsg_ids))
            _delete_rows(db, models.E2EEMessageEnvelope, models.E2EEMessageEnvelope.message_id.in_(dmsg_ids))
            _delete_rows(db, models.Message, models.Message.id.in_(dmsg_ids))
        _delete_rows(db, models.DMRead, models.DMRead.dm_id.in_(doomed_dms))
        _delete_rows(db, models.DMParticipant, models.DMParticipant.dm_id.in_(doomed_dms))
        _delete_rows(db, models.DM, models.DM.id.in_(doomed_dms))

    _delete_rows(db, models.DMParticipant, models.DMParticipant.user_id == uid)
    _delete_rows(db, models.DMRead, models.DMRead.user_id == uid)
    _delete_rows(db, models.Reaction, models.Reaction.user_id == uid)
    _delete_rows(db, models.FriendRequest, or_(models.FriendRequest.from_user_id == uid,
                                               models.FriendRequest.to_user_id == uid))
    _delete_rows(db, models.Friendship, or_(models.Friendship.user_a_id == uid,
                                            models.Friendship.user_b_id == uid))
    _delete_rows(db, models.Block, or_(models.Block.user_id == uid,
                                       models.Block.blocked_user_id == uid))
    _delete_rows(db, models.Notification, models.Notification.user_id == uid)
    _delete_rows(db, models.ServerBan, or_(models.ServerBan.user_id == uid,
                                           models.ServerBan.banned_by == uid))
    _delete_rows(db, models.TrustedDevice, models.TrustedDevice.user_id == uid)
    _delete_rows(db, models.LoginCode, or_(models.LoginCode.user_id == uid,
                                           models.LoginCode.created_by == uid))
    _delete_rows(db, models.PasswordResetCode, models.PasswordResetCode.user_id == uid)
    _delete_rows(db, models.ChatLock, models.ChatLock.user_id == uid)
    _delete_rows(db, models.ChatClear, models.ChatClear.user_id == uid)
    _delete_rows(db, models.ChannelRead, models.ChannelRead.user_id == uid)
    _delete_rows(db, models.SavedMessage, models.SavedMessage.user_id == uid)
    _delete_rows(db, models.PushSubscription, models.PushSubscription.user_id == uid)
    _delete_rows(db, models.AppSetting,
                 models.AppSetting.key == shop_store.setting_key(uid))
    # E2EE key directory, ciphertext addressed to the account, and any
    # unreferenced envelopes created by it.
    device_pks = [r[0] for r in db.query(models.E2EEDevice.id).filter(
        models.E2EEDevice.user_id == uid).all()]
    if device_pks:
        _delete_rows(db, models.E2EEOneTimeKey,
                     models.E2EEOneTimeKey.device_pk.in_(device_pks))
    _delete_rows(db, models.E2EEDevice, models.E2EEDevice.user_id == uid)
    _delete_rows(db, models.E2EEMessageEnvelope,
                 or_(models.E2EEMessageEnvelope.recipient_user_id == uid,
                     models.E2EEMessageEnvelope.sender_user_id == uid))
    _delete_rows(db, models.CutsceneView, models.CutsceneView.user_id == uid)
    _delete_rows(db, models.StoryRun, models.StoryRun.user_id == uid)
    _delete_rows(db, models.ServerInvite, models.ServerInvite.created_by == uid)
    _delete_rows(db, models.ServerMember, models.ServerMember.user_id == uid)
    _delete_rows(db, models.UserRole, models.UserRole.user_id == uid)
    _delete_rows(db, models.UserBadge, models.UserBadge.user_id == uid)
    _delete_rows(db, models.BadgeExclusion, models.BadgeExclusion.user_id == uid)
    _delete_rows(db, models.FeedbackVote, models.FeedbackVote.user_id == uid)
    feedback_ids = [r[0] for r in db.query(models.FeedbackSuggestion.id).filter(
        models.FeedbackSuggestion.user_id == uid).all()]
    if feedback_ids:
        _delete_rows(db, models.FeedbackVote,
                     models.FeedbackVote.feedback_id.in_(feedback_ids))
        _delete_rows(db, models.FeedbackSuggestion,
                     models.FeedbackSuggestion.id.in_(feedback_ids))
    _delete_rows(db, models.PollVote, models.PollVote.user_id == uid)

    db.delete(target)
    db.commit()


# ---------- identity ----------

@router.get("/me")
def admin_me(user: models.User = Depends(get_current_user),
             db: Session = Depends(get_db)):
    """Any client can ask: 'should I show the admin panel?'"""
    roles = user_roles(db, user)
    permissions = user_permissions(db, user)
    return {
        "superadmin": is_superadmin(user),
        "developer": is_developer(user),
        "admin": is_admin_user(db, user),
        "username": user.username,
        "permissions": sorted(permissions),
        "roles": [{
            "id": role.id,
            "name": role.name,
            "color": role.color or "#00e0ff",
        } for role in roles],
        "role_permissions": ROLE_PERMISSIONS,
    }


# ---------- dashboard ----------

@router.get("/stats")
def admin_stats(user: models.User = Depends(require_admin),
                db: Session = Depends(get_db)):
    return {
        "users": db.query(models.User).count(),
        "deactivated": db.query(models.User).filter(
            models.User.deactivated == True).count(),  # noqa: E712
        "online": len(manager.online_user_ids()),
        "servers": db.query(models.Server).count(),
        "public_servers": db.query(models.Server).filter(
            models.Server.is_public == True).count(),  # noqa: E712
        "channels": db.query(models.Channel).count(),
        "messages": db.query(models.Message).count(),
        "dms": db.query(models.DM).count(),
        "devices": db.query(models.TrustedDevice).count(),
    }


# ---------- users ----------

@router.get("/users")
def admin_users(q: str = "", user: models.User = Depends(require_cap("users")),
                db: Session = Depends(get_db)):
    query = db.query(models.User).order_by(models.User.created_at.asc())
    if q.strip():
        like = f"%{q.strip()}%"
        query = query.filter(or_(models.User.username.ilike(like),
                                 models.User.email.ilike(like)))
    users = query.limit(500).all()

    member_counts = dict(db.query(models.ServerMember.user_id, func.count())
                         .group_by(models.ServerMember.user_id).all())
    msg_counts = dict(db.query(models.Message.author_id, func.count())
                      .group_by(models.Message.author_id).all())

    roles_by_user: dict[str, list[dict]] = {}
    role_rows = (db.query(models.UserRole.user_id, models.Role)
                 .join(models.Role, models.Role.id == models.UserRole.role_id)
                 .order_by(models.Role.name.asc()).all())
    for uid, role in role_rows:
        roles_by_user.setdefault(uid, []).append({
            "id": role.id,
            "name": role.name,
            "color": role.color or "#00e0ff",
        })

    out = []
    for u in users:
        out.append({
            "id": u.id,
            "username": u.username,
            "email": u.email or "",
            "status": u.status or "offline",
            "presence": presence.effective_status(u),
            "deactivated": bool(u.deactivated),
            "is_bot": bool(u.is_bot),
            "totp_enabled": bool(u.totp_enabled),
            "email_2fa_enabled": bool(u.email_2fa_enabled),
            "superadmin": is_superadmin(u),
            "roles": roles_by_user.get(u.id, []),
            "created_at": serializers.to_iso(u.created_at),
            "last_seen": serializers.to_iso(u.last_seen),
            "ipv4": u.ipv4 or "",
            "ipv6": u.ipv6 or "",
            "ip_last_seen": serializers.to_iso(u.ip_last_seen),
            "ip_source": u.ip_source or "",
            "servers": member_counts.get(u.id, 0),
            "messages": msg_counts.get(u.id, 0),
        })
    return {"users": out}


@router.post("/users/{user_id}/deactivate")
async def admin_deactivate_user(user_id: str,
                                user: models.User = Depends(require_cap("users")),
                                db: Session = Depends(get_db)):
    target = _user_or_404(db, user_id)
    if is_superadmin(target) and not is_undeletable_account(target):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                            detail="Global admins can't be deactivated")
    target.deactivated = True
    target.token_version = int(target.token_version or 0) + 1
    target.sudo_until = None
    _delete_rows(db, models.TrustedDevice, models.TrustedDevice.user_id == target.id)
    _delete_rows(db, models.PasswordResetCode, models.PasswordResetCode.user_id == target.id)
    db.commit()
    _audit(db, user, "deactivate_user", target=target.username)
    await manager.close_user(target.id, 4403, "Account deactivated")
    return {"success": True}


@router.post("/users/{user_id}/reactivate")
def admin_reactivate_user(user_id: str,
                          user: models.User = Depends(require_cap("users")),
                          db: Session = Depends(get_db)):
    target = _user_or_404(db, user_id)
    target.deactivated = False
    target.token_version = int(target.token_version or 0) + 1
    target.sudo_until = None
    db.commit()
    _audit(db, user, "reactivate_user", target=target.username)
    return {"success": True}


@router.post("/users/{user_id}/revoke-sessions")
async def admin_revoke_user_sessions(user_id: str,
                                     user: models.User = Depends(require_cap("users")),
                                     db: Session = Depends(get_db)):
    """Sign a user out everywhere: tokens, remembered devices, live sockets."""
    target = _user_or_404(db, user_id)
    now = models.utcnow()
    target.token_version = int(target.token_version or 0) + 1
    target.sudo_until = None
    target.otp_hash = ""
    target.otp_expires_at = None
    target.otp_attempts = 0
    devices = db.query(models.TrustedDevice).filter(
        models.TrustedDevice.user_id == target.id
    ).delete(synchronize_session=False)
    codes = db.query(models.LoginCode).filter(
        models.LoginCode.user_id == target.id,
        models.LoginCode.used_at.is_(None),
        models.LoginCode.revoked_at.is_(None),
    ).update({
        "revoked_at": now,
        "revoked_by": user.username or "admin",
    }, synchronize_session=False)
    reset_codes = db.query(models.PasswordResetCode).filter(
        models.PasswordResetCode.user_id == target.id
    ).delete(synchronize_session=False)
    db.commit()
    _audit(db, user, "revoke_user_sessions", target=target.username,
           detail=f"devices={devices} codes={codes} reset_codes={reset_codes}")
    await manager.close_user(target.id, 4401, "Session revoked by admin")
    return {
        "success": True,
        "sessions_revoked": True,
        "devices_revoked": devices,
        "codes_revoked": codes,
        "reset_codes_revoked": reset_codes,
    }


@router.post("/users/{user_id}/login-code")
def admin_generate_login_code(user_id: str, response: Response,
                              user: models.User = Depends(require_superadmin),
                              db: Session = Depends(get_db)):
    """Superadmin-only: create a single-use code that signs in as the target."""
    target = _user_or_404(db, user_id)
    if target.deactivated:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                            detail="Reactivate this account before generating a login code")
    if target.is_bot:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                            detail="Bot accounts cannot receive login codes")

    raw = ""
    code_hash = ""
    for _ in range(5):
        raw = generate_login_code()
        code_hash = hash_login_code(raw)
        if not db.query(models.LoginCode.id).filter(
                models.LoginCode.code_hash == code_hash).first():
            break
    else:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                            detail="Could not generate a unique login code")

    now = datetime.now(timezone.utc)
    expires_at = now + timedelta(minutes=LOGIN_CODE_TTL_MINUTES)
    # Only the newest code for an account is valid.
    db.query(models.LoginCode).filter(
        models.LoginCode.user_id == target.id,
        models.LoginCode.used_at.is_(None),
        models.LoginCode.revoked_at.is_(None),
    ).update({
        "revoked_at": now,
        "revoked_by": user.username or "admin",
    }, synchronize_session=False)

    row = models.LoginCode(
        user_id=target.id,
        code_hash=code_hash,
        token_version=int(target.token_version or 0),
        created_by=user.id,
        created_by_username=user.username or "",
        created_at=now,
        expires_at=expires_at,
    )
    db.add(row)
    db.commit()
    _audit(db, user, "generate_login_code", target=target.username,
           detail=f"expires={serializers.to_iso(expires_at)}")
    response.headers["Cache-Control"] = "no-store"
    response.headers["Pragma"] = "no-cache"
    return {
        "success": True,
        "code": raw,
        "user_id": target.id,
        "username": target.username,
        "expires_at": serializers.to_iso(expires_at),
        "expires_minutes": LOGIN_CODE_TTL_MINUTES,
    }


@router.delete("/users/{user_id}")
async def admin_delete_user(user_id: str,
                            user: models.User = Depends(require_cap("users")),
                            db: Session = Depends(get_db)):
    target = _user_or_404(db, user_id)
    if is_undeletable_account(target):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                            detail="This account can be deactivated but cannot be deleted")
    if is_superadmin(target):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                            detail="Global admins can't be deleted")
    username = target.username
    uid = target.id
    _purge_user(db, target)
    _audit(db, user, "delete_user", target=username)
    await manager.close_user(uid, 4403, "Account deleted")
    return {"success": True, "deleted": username}


# ---------- servers ----------

@router.get("/servers")
def admin_servers(user: models.User = Depends(require_cap("servers")),
                  db: Session = Depends(get_db)):
    servers = db.query(models.Server).order_by(models.Server.created_at.asc()).all()

    member_counts = dict(db.query(models.ServerMember.server_id, func.count())
                         .group_by(models.ServerMember.server_id).all())
    chan_counts = dict(db.query(models.Channel.server_id, func.count())
                       .group_by(models.Channel.server_id).all())
    msg_counts = dict(db.query(models.Channel.server_id, func.count(models.Message.id))
                      .join(models.Message, models.Message.channel_id == models.Channel.id)
                      .group_by(models.Channel.server_id).all())

    owner_ids = {s.owner_id for s in servers}
    owners = {}
    if owner_ids:
        owners = {u.id: u.username for u in db.query(models.User).filter(
            models.User.id.in_(owner_ids)).all()}

    out = []
    for s in servers:
        out.append({
            "id": s.id,
            "name": s.name,
            "description": s.description or "",
            "owner_id": s.owner_id,
            "owner": owners.get(s.owner_id, "?"),
            "is_public": bool(getattr(s, "is_public", False)),
            "members": member_counts.get(s.id, 0),
            "channels": chan_counts.get(s.id, 0),
            "messages": msg_counts.get(s.id, 0),
            "invite_code": s.invite_code,
            "created_at": serializers.to_iso(s.created_at),
        })
    return {"servers": out}


class AdminServerUpdate(BaseModel):
    name: str | None = None
    description: str | None = None


@router.patch("/servers/{server_id}")
def admin_update_server(server_id: str, body: AdminServerUpdate,
                        user: models.User = Depends(require_cap("servers")),
                        db: Session = Depends(get_db)):
    server = _server_or_404(db, server_id)
    if body.name is not None and body.name.strip():
        server.name = body.name.strip()
    if body.description is not None:
        server.description = body.description
    db.commit()
    db.refresh(server)
    _audit(db, user, "rename_server", target=server.name, detail=f"id={server.id}")
    return {"success": True, "server": serializers.server_to_dict(server, db, server.owner_id)}


@router.delete("/servers/{server_id}")
async def admin_delete_server(server_id: str, force: bool = False,
                              user: models.User = Depends(require_cap("servers")),
                              db: Session = Depends(get_db)):
    server = _server_or_404(db, server_id)
    if getattr(server, "is_public", False) and not force:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                            detail="This is the public room - pass ?force=1 to delete it anyway")
    member_ids = [r[0] for r in db.query(models.ServerMember.user_id).filter(
        models.ServerMember.server_id == server.id).all()]
    srv_name = server.name
    _purge_server(db, server)
    db.commit()
    _audit(db, user, "delete_server", target=srv_name)
    for uid in member_ids:
        await manager.send_to_user(uid, ws_payload(SERVER_MEMBER_REMOVE, {
            "server_id": server_id,
            "user_id": uid,
            "reason": "server_deleted",
            "server_name": srv_name,
        }))
    return {"success": True}


# ---------- messages ----------

@router.get("/messages")
def admin_messages(q: str = "", limit: int = 50,
                   user: models.User = Depends(require_cap("messages")),
                   db: Session = Depends(get_db)):
    limit = max(1, min(limit, 200))
    query = db.query(models.Message).order_by(models.Message.created_at.desc())
    if q.strip():
        query = query.filter(models.Message.content.ilike(f"%{q.strip()}%"))
    msgs = query.limit(limit).all()

    out = []
    for m in msgs:
        place = ""
        if m.channel_id:
            channel = db.query(models.Channel).filter(
                models.Channel.id == m.channel_id).first()
            if channel:
                srv = db.query(models.Server).filter(
                    models.Server.id == channel.server_id).first()
                place = f"#{channel.name}"
                if srv:
                    place += f" · {srv.name}"
        elif m.dm_id:
            place = "Direct message"
        out.append({
            "id": m.id,
            "content": m.content or "",
            "author_id": m.author_id,
            "author_name": m.author.username if m.author else "Unknown",
            "channel_id": m.channel_id or "",
            "dm_id": m.dm_id or "",
            "place": place,
            "created_at": serializers.to_iso(m.created_at),
        })
    return {"messages": out}


@router.delete("/messages/{message_id}")
async def admin_delete_message(message_id: str,
                               user: models.User = Depends(require_cap("messages")),
                               db: Session = Depends(get_db)):
    msg = db.query(models.Message).filter(models.Message.id == message_id).first()
    if not msg:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Message not found")

    channel_id = msg.channel_id or ""
    dm_id = msg.dm_id or ""
    targets = []
    if channel_id:
        channel = db.query(models.Channel).filter(models.Channel.id == channel_id).first()
        if channel:
            targets = [r[0] for r in db.query(models.ServerMember.user_id).filter(
                models.ServerMember.server_id == channel.server_id).all()]
    elif dm_id:
        targets = [r[0] for r in db.query(models.DMParticipant.user_id).filter(
            models.DMParticipant.dm_id == dm_id).all()]

    excerpt = (msg.content or "")[:120]
    _delete_rows(db, models.Attachment, models.Attachment.message_id == message_id)
    _delete_rows(db, models.Reaction, models.Reaction.message_id == message_id)
    _delete_rows(db, models.E2EEMessageEnvelope,
                 models.E2EEMessageEnvelope.message_id == message_id)
    db.delete(msg)
    db.commit()
    _audit(db, user, "delete_message", target=message_id, detail=excerpt)

    if targets:
        await manager.send_to_users(targets, ws_payload(MESSAGE_DELETE, {
            "message_id": message_id,
            "channel_id": channel_id,
            "dm_id": dm_id,
        }))
    return {"success": True}


# ---------- remembered devices ----------

@router.get("/devices")
def admin_devices(user: models.User = Depends(require_cap("devices")),
                  db: Session = Depends(get_db)):
    rows = db.query(models.TrustedDevice).order_by(
        models.TrustedDevice.created_at.desc()).all()
    usernames = {u.id: u.username for u in db.query(models.User).all()}
    out = [{
        "id": r.id,
        "user_id": r.user_id,
        "username": usernames.get(r.user_id, "?"),
        "name": r.name or "",
        "created_at": serializers.to_iso(r.created_at),
        "expires_at": serializers.to_iso(r.expires_at),
        "last_used_at": serializers.to_iso(r.last_used_at),
    } for r in rows]
    return {"devices": out}


@router.delete("/devices/{device_id}")
def admin_revoke_device(device_id: str,
                        user: models.User = Depends(require_cap("devices")),
                        db: Session = Depends(get_db)):
    row = db.query(models.TrustedDevice).filter(models.TrustedDevice.id == device_id).first()
    if not row:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Device not found")
    uid = row.user_id
    db.delete(row)
    db.commit()
    _audit(db, user, "revoke_device", target=uid)
    return {"success": True}


# ---------- broadcast ----------

class BroadcastRequest(BaseModel):
    title: str
    body: str = ""


@router.post("/broadcast")
async def admin_broadcast(body: BroadcastRequest,
                          user: models.User = Depends(require_cap("broadcast")),
                          db: Session = Depends(get_db)):
    title = body.title.strip()
    if not title:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                            detail="Title is required")
    user_ids = [r[0] for r in db.query(models.User.id).all()]
    for uid in user_ids:
        await notify_user(db, uid, "admin", title, body.body.strip())
    _audit(db, user, "broadcast", target=title[:160])
    return {"success": True, "sent": len(user_ids)}


# ---------- live events (songs player + rickroll) ----------

class SongsEventRequest(BaseModel):
    source: str
    repeat: bool = False


async def _broadcast_event_state():
    state = live_events.get_state()
    await manager.broadcast(ws_payload(
        live_events.EVENT_STATE, {"songs": state["songs"]}))
    return state


@router.post("/events/songs")
async def admin_start_songs(body: SongsEventRequest,
                            user: models.User = Depends(require_cap("events")),
                            db: Session = Depends(get_db)):
    try:
        kind, video_id = live_events.parse_youtube_source(body.source)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                            detail=str(exc))
    live_events.start_songs(kind, video_id, body.repeat, user.username)
    state = await _broadcast_event_state()
    _audit(db, user, "event_songs_start", target=f"{kind}:{video_id}",
           detail="repeat" if body.repeat else "once")
    return state


@router.post("/events/songs/stop")
async def admin_stop_songs(user: models.User = Depends(require_cap("events")),
                           db: Session = Depends(get_db)):
    live_events.stop_songs()
    state = await _broadcast_event_state()
    _audit(db, user, "event_songs_stop")
    return state


@router.post("/events/rickroll")
async def admin_rickroll(user: models.User = Depends(require_cap("events")),
                         db: Session = Depends(get_db)):
    payload = {
        "action": "play",
        "video_id": live_events.RICKROLL_VIDEO_ID,
        "started_at": live_events.now_iso(),
        "by": user.username,
    }
    await manager.broadcast(ws_payload(live_events.EVENT_RICKROLL, payload))
    _audit(db, user, "event_rickroll")
    return {"success": True, **payload}


@router.post("/events/rickroll/stop")
async def admin_rickroll_stop(user: models.User = Depends(require_cap("events")),
                              db: Session = Depends(get_db)):
    await manager.broadcast(ws_payload(
        live_events.EVENT_RICKROLL, {"action": "stop"}))
    _audit(db, user, "event_rickroll_stop")
    return {"success": True}


# ---------- cutscenes (custom-CSS full-screen moments) ----------

class CutsceneTemplateRequest(BaseModel):
    name: str
    description: str = ""
    html: str = ""
    css: str = ""


class CutsceneTemplatePatchRequest(BaseModel):
    name: str | None = None
    description: str | None = None
    html: str | None = None
    css: str | None = None


class CutsceneSendRequest(BaseModel):
    template_id: str = ""
    title: str
    message: str = ""
    html: str | None = None
    css: str | None = None
    audience: str = "all"
    user_ids: list[str] = []
    duration_seconds: int = 0
    dismissible: bool = True


def _cutscene_template_or_404(db: Session, template_id: str) -> models.CutsceneTemplate:
    template = db.query(models.CutsceneTemplate).filter(
        models.CutsceneTemplate.id == template_id).first()
    if not template:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND,
                            detail="Template not found")
    return template


def _cutscene_or_404(db: Session, scene_id: str) -> models.Cutscene:
    scene = db.query(models.Cutscene).filter(models.Cutscene.id == scene_id).first()
    if not scene:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND,
                            detail="Cutscene not found")
    return scene


def _clean_template_name(db: Session, raw: str, exclude_id: str = "") -> str:
    name = (raw or "").strip()
    if len(name) < 2 or len(name) > 64:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                            detail="Template name must be 2-64 characters")
    query = db.query(models.CutsceneTemplate).filter(
        func.lower(models.CutsceneTemplate.name) == name.lower())
    if exclude_id:
        query = query.filter(models.CutsceneTemplate.id != exclude_id)
    if query.first():
        raise HTTPException(status_code=status.HTTP_409_CONFLICT,
                            detail="A template with that name already exists")
    return name


@router.get("/cutscenes")
def admin_cutscenes(user: models.User = Depends(require_cap("broadcast")),
                    db: Session = Depends(get_db)):
    """Templates, recent sent cutscenes and the people who can receive them."""
    cutscene_lib.ensure_builtin_templates(db)
    templates = db.query(models.CutsceneTemplate).order_by(
        models.CutsceneTemplate.name.asc()).all()
    scenes = db.query(models.Cutscene).order_by(
        models.Cutscene.created_at.desc()).limit(60).all()
    users = db.query(models.User).filter(
        models.User.is_bot.isnot(True),
        models.User.deactivated.isnot(True),
    ).order_by(models.User.username.asc()).all()
    return {
        "templates": [cutscene_lib.template_to_dict(t) for t in templates],
        "scenes": [cutscene_lib.scene_to_admin_dict(db, s) for s in scenes],
        "users": [{"id": u.id, "username": u.username} for u in users],
    }


@router.post("/cutscenes/templates")
def admin_create_cutscene_template(body: CutsceneTemplateRequest,
                                   user: models.User = Depends(require_cap("broadcast")),
                                   db: Session = Depends(get_db)):
    from ..html_safety import sanitize_css, sanitize_html
    name = _clean_template_name(db, body.name)
    html = sanitize_html((body.html or "").strip() or cutscene_lib.DEFAULT_HTML)
    css = sanitize_css(body.css or "")
    template = models.CutsceneTemplate(
        name=name,
        description=(body.description or "").strip()[:255],
        html=html,
        css=css,
        builtin=False,
        created_by=user.id,
    )
    db.add(template)
    db.commit()
    db.refresh(template)
    _audit(db, user, "create_cutscene_template", target=name)
    return {"success": True, "template": cutscene_lib.template_to_dict(template)}


@router.patch("/cutscenes/templates/{template_id}")
def admin_update_cutscene_template(template_id: str,
                                   body: CutsceneTemplatePatchRequest,
                                   user: models.User = Depends(require_cap("broadcast")),
                                   db: Session = Depends(get_db)):
    template = _cutscene_template_or_404(db, template_id)
    if template.builtin:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                            detail="Built-in templates are read-only — duplicate it to customise it")
    if body.name is not None:
        template.name = _clean_template_name(db, body.name, exclude_id=template.id)
    if body.description is not None:
        template.description = body.description.strip()[:255]
    if body.html is not None:
        from ..html_safety import sanitize_html
        template.html = sanitize_html(body.html.strip() or cutscene_lib.DEFAULT_HTML)
    if body.css is not None:
        from ..html_safety import sanitize_css
        template.css = sanitize_css(body.css)
    template.updated_at = models.utcnow()
    db.commit()
    db.refresh(template)
    _audit(db, user, "update_cutscene_template", target=template.name)
    return {"success": True, "template": cutscene_lib.template_to_dict(template)}


@router.delete("/cutscenes/templates/{template_id}")
def admin_delete_cutscene_template(template_id: str,
                                   user: models.User = Depends(require_cap("broadcast")),
                                   db: Session = Depends(get_db)):
    template = _cutscene_template_or_404(db, template_id)
    if template.builtin:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                            detail="Built-in templates cannot be deleted")
    name = template.name
    db.delete(template)
    db.commit()
    _audit(db, user, "delete_cutscene_template", target=name)
    return {"success": True}


@router.post("/cutscenes")
async def admin_send_cutscene(body: CutsceneSendRequest,
                              user: models.User = Depends(require_cap("broadcast")),
                              db: Session = Depends(get_db)):
    title = (body.title or "").strip()
    if not title:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                            detail="Title is required")
    if len(title) > 160:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                            detail="Title must be 160 characters or less")
    message = (body.message or "").strip()
    if len(message) > 8000:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                            detail="Message must be 8000 characters or less")

    template = None
    if (body.template_id or "").strip():
        template = _cutscene_template_or_404(db, body.template_id.strip())
    from ..html_safety import sanitize_css, sanitize_html
    html = body.html if body.html is not None else (template.html if template else "")
    css = body.css if body.css is not None else (template.css if template else "")
    html = sanitize_html((html or "").strip() or cutscene_lib.DEFAULT_HTML)
    css = sanitize_css(css or "")

    audience = "users" if (body.audience or "").strip() == "users" else "all"
    target_ids: list[str] = []
    if audience == "users":
        wanted = list(dict.fromkeys(str(v) for v in (body.user_ids or []) if str(v)))
        if not wanted:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                                detail="Pick at least one person for a specific-audience cutscene")
        rows = db.query(models.User.id).filter(
            models.User.id.in_(wanted),
            models.User.is_bot.isnot(True),
            models.User.deactivated.isnot(True),
        ).all()
        target_ids = [row[0] for row in rows]
        if not target_ids:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                                detail="None of those accounts can receive a cutscene")

    duration = max(0, min(int(body.duration_seconds or 0), 3600))
    now = models.utcnow()
    scene = models.Cutscene(
        template_id=template.id if template else "",
        template_name=template.name if template else "Custom",
        title=title,
        message=message,
        html=html,
        css=css,
        audience=audience,
        target_user_ids=json.dumps(target_ids),
        duration_seconds=duration,
        dismissible=bool(body.dismissible),
        status="active",
        created_by=user.username,
        sent_at=now,
        expires_at=(now + timedelta(seconds=duration)) if duration else None,
    )
    db.add(scene)
    db.commit()
    db.refresh(scene)

    targets = cutscene_lib.scene_target_ids(db, scene)
    online = sum(1 for uid in targets if manager.is_online(uid))
    await manager.send_to_users(
        targets,
        ws_payload(cutscene_lib.CUTSCENE_SHOW, cutscene_lib.scene_to_payload(scene)),
    )
    _audit(db, user, "send_cutscene", target=title[:160],
           detail=f"{'everyone' if audience == 'all' else str(len(targets)) + ' people'}"
                  f" · {duration or 'manual'}s")
    return {
        "success": True,
        "cutscene": cutscene_lib.scene_to_admin_dict(db, scene),
        "sent": len(targets),
        "online": online,
    }


@router.post("/cutscenes/{scene_id}/stop")
async def admin_stop_cutscene(scene_id: str,
                              user: models.User = Depends(require_cap("broadcast")),
                              db: Session = Depends(get_db)):
    scene = _cutscene_or_404(db, scene_id)
    targets = cutscene_lib.scene_target_ids(db, scene)
    scene.status = "stopped"
    db.commit()
    await manager.send_to_users(
        targets,
        ws_payload(cutscene_lib.CUTSCENE_STOP, {"action": "stop", "id": scene.id}),
    )
    _audit(db, user, "stop_cutscene", target=(scene.title or "")[:160])
    return {"success": True, "cutscene": cutscene_lib.scene_to_admin_dict(db, scene)}


@router.delete("/cutscenes/{scene_id}")
async def admin_delete_cutscene(scene_id: str,
                                user: models.User = Depends(require_cap("broadcast")),
                                db: Session = Depends(get_db)):
    scene = _cutscene_or_404(db, scene_id)
    title = scene.title or ""
    targets = cutscene_lib.scene_target_ids(db, scene)
    _delete_rows(db, models.CutsceneView, models.CutsceneView.cutscene_id == scene.id)
    db.delete(scene)
    db.commit()
    await manager.send_to_users(
        targets,
        ws_payload(cutscene_lib.CUTSCENE_STOP, {"action": "stop", "id": scene_id}),
    )
    _audit(db, user, "delete_cutscene", target=title[:160])
    return {"success": True}


# ---------- interactive stories (branching story moments) ----------

STORY_STEP_ID_RE = re.compile(r"^[0-9a-f]{32}$")
STORY_CHOICE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,32}$")


class StoryChoiceRequest(BaseModel):
    id: str = ""
    label: str = ""
    next_step_id: str = ""


class StoryStepRequest(BaseModel):
    id: str = ""
    name: str = ""
    title: str = ""
    message: str = ""
    html: str = ""
    css: str = ""
    template_id: str = ""
    template_name: str = ""
    choices: list[StoryChoiceRequest] = []


class StorySaveRequest(BaseModel):
    story_id: str = ""
    title: str = ""
    description: str = ""
    audience: str = "all"
    user_ids: list[str] = []
    reward_badge_id: str = ""
    reward_text: str = ""
    reward_link_label: str = ""
    reward_link_url: str = ""
    steps: list[StoryStepRequest] = []


def _story_or_404(db: Session, story_id: str) -> models.Story:
    story = db.query(models.Story).filter(models.Story.id == story_id).first()
    if not story:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND,
                            detail="Story not found")
    return story


def _normalize_story_steps(db: Session, story_id: str,
                           raw_steps: list[StoryStepRequest]) -> list[dict]:
    if not raw_steps:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                            detail="Add at least one story step")
    if len(raw_steps) > story_lib.MAX_STEPS:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                            detail=f"A story can have at most {story_lib.MAX_STEPS} steps")

    step_ids: list[str] = []
    used: set[str] = set()
    for raw in raw_steps:
        wanted = (raw.id or "").strip()
        if wanted and not STORY_STEP_ID_RE.fullmatch(wanted):
            wanted = ""
        if wanted and wanted in used:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                                detail="Two steps cannot share the same id")
        if wanted:
            clash = db.query(models.StoryStep).filter(
                models.StoryStep.id == wanted,
                models.StoryStep.story_id != story_id,
            ).first()
            if clash:
                raise HTTPException(status_code=status.HTTP_409_CONFLICT,
                                    detail="That step id belongs to another story")
        else:
            wanted = models.gen_id()
            while wanted in used or db.query(models.StoryStep).filter(
                    models.StoryStep.id == wanted).first():
                wanted = models.gen_id()
        used.add(wanted)
        step_ids.append(wanted)
    step_id_set = set(step_ids)

    normalized: list[dict] = []
    for index, (raw, step_id) in enumerate(zip(raw_steps, step_ids)):
        name = (raw.name or "").strip()[:64] or f"Step {index + 1}"
        title = (raw.title or "").strip()
        if len(title) > 160:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                                detail=f"Title on {name} must be 160 characters or less")
        message = (raw.message or "").strip()
        if len(message) > 8000:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                                detail=f"Message on {name} must be 8000 characters or less")
        from ..html_safety import sanitize_css, sanitize_html
        html = sanitize_html((raw.html or "").strip() or story_lib.DEFAULT_STORY_HTML)
        css = sanitize_css(raw.css or "")

        template_id = (raw.template_id or "").strip()
        template = None
        if template_id:
            template = db.query(models.CutsceneTemplate).filter(
                models.CutsceneTemplate.id == template_id).first()
        if template:
            template_id = template.id
            template_name = template.name
        else:
            template_id = ""
            template_name = (raw.template_name or "").strip()[:64] or "Custom"

        raw_choices = list(raw.choices or [])
        if len(raw_choices) > story_lib.MAX_CHOICES:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                                detail=f"{name} can have at most {story_lib.MAX_CHOICES} choices")
        choices: list[dict] = []
        choice_ids: set[str] = set()
        for choice_index, choice in enumerate(raw_choices):
            label = (choice.label or "").strip()
            if not label:
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                                    detail=f"Choice {choice_index + 1} on {name} needs a label")
            if len(label) > 80:
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                                    detail=f"Choice labels on {name} must be 80 characters or less")
            next_id = (choice.next_step_id or "").strip() or story_lib.STORY_END
            if next_id not in step_id_set and next_id != story_lib.STORY_END:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"The choice \"{label}\" on {name} points to a missing step",
                )
            choice_id = (choice.id or "").strip()
            if not STORY_CHOICE_ID_RE.fullmatch(choice_id or "") or choice_id in choice_ids:
                choice_id = models.gen_id()[:16]
                while choice_id in choice_ids:
                    choice_id = models.gen_id()[:16]
            choice_ids.add(choice_id)
            choices.append({
                "id": choice_id,
                "label": label,
                "next_step_id": next_id,
            })
        normalized.append({
            "id": step_id,
            "position": index,
            "name": name,
            "title": title,
            "message": message,
            "html": html,
            "css": css,
            "template_id": template_id,
            "template_name": template_name,
            "choices": choices,
        })
    return normalized


def _apply_story_fields(db: Session, story: models.Story,
                        body: StorySaveRequest) -> None:
    title = (body.title or "").strip()
    if len(title) > 160:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                            detail="Title must be 160 characters or less")
    description = (body.description or "").strip()
    if len(description) > 1000:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                            detail="Description must be 1000 characters or less")

    audience = "users" if (body.audience or "").strip() == "users" else "all"
    target_ids: list[str] = []
    if audience == "users":
        wanted = list(dict.fromkeys(
            str(value).strip() for value in (body.user_ids or []) if str(value).strip()))
        if wanted:
            rows = db.query(models.User.id).filter(
                models.User.id.in_(wanted),
                models.User.is_bot.isnot(True),
                models.User.deactivated.isnot(True),
            ).all()
            active = {row[0] for row in rows}
            target_ids = [uid for uid in wanted if uid in active]
            if not target_ids:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="None of those accounts can receive a story",
                )

    badge_id = (body.reward_badge_id or "").strip()
    if badge_id and not db.query(models.Badge).filter(models.Badge.id == badge_id).first():
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                            detail="Reward badge not found")
    reward_text = (body.reward_text or "").strip()
    if len(reward_text) > 255:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                            detail="Reward text must be 255 characters or less")
    link_label = (body.reward_link_label or "").strip()
    if len(link_label) > 64:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                            detail="Reward link label must be 64 characters or less")
    link_url = (body.reward_link_url or "").strip()
    if link_url:
        if len(link_url) > 500 or not re.match(r"^https?://[^\s]+$", link_url, re.IGNORECASE):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Reward link must be a valid http:// or https:// URL",
            )
        if not link_label:
            link_label = "Open link"
    else:
        link_label = ""

    story.title = title
    story.description = description
    story.audience = audience
    story.target_user_ids = json.dumps(target_ids)
    story.reward_badge_id = badge_id
    story.reward_text = reward_text
    story.reward_link_label = link_label
    story.reward_link_url = link_url


def _validate_story_for_publish(db: Session, story: models.Story,
                                steps: list[models.StoryStep]) -> None:
    if not (story.title or "").strip():
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                            detail="Add a title before publishing")
    if not steps:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                            detail="Add at least one story step before publishing")
    if story.audience == "users" and not story_lib.story_target_ids(db, story):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                            detail="Pick at least one active person before publishing")
    if story.reward_badge_id and not db.query(models.Badge).filter(
            models.Badge.id == story.reward_badge_id).first():
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                            detail="The reward badge no longer exists")

    choices_by_id = {step.id: story_lib.step_choices(step) for step in steps}
    good: set[str] = set()
    changed = True
    while changed:
        changed = False
        for step in steps:
            if step.id in good:
                continue
            choices = choices_by_id[step.id]
            if not choices or any(
                choice["next_step_id"] == story_lib.STORY_END
                or choice["next_step_id"] in good
                for choice in choices
            ):
                good.add(step.id)
                changed = True
    if any(step.id not in good for step in steps):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Every story step must lead to an ending. Check choices for a dead-end loop.",
        )


@router.get("/stories")
def admin_stories(user: models.User = Depends(require_cap("broadcast")),
                  db: Session = Depends(get_db)):
    """Story list plus builder options (templates, people, reward badges)."""
    cutscene_lib.ensure_builtin_templates(db)
    stories = db.query(models.Story).order_by(
        models.Story.updated_at.desc(), models.Story.created_at.desc()).all()
    templates = db.query(models.CutsceneTemplate).order_by(
        models.CutsceneTemplate.name.asc()).all()
    users = db.query(models.User).filter(
        models.User.is_bot.isnot(True),
        models.User.deactivated.isnot(True),
    ).order_by(models.User.username.asc()).all()
    badges = db.query(models.Badge).order_by(models.Badge.name.asc()).all()
    return {
        "stories": [story_lib.story_to_admin_dict(db, story) for story in stories],
        "templates": [cutscene_lib.template_to_dict(template) for template in templates],
        "users": [{"id": row.id, "username": row.username} for row in users],
        "badges": [{
            "id": badge.id,
            "name": badge.name,
            "description": badge.description or "",
            "color": badge.color or "#00e0ff",
            "rarity": badge.rarity or "common",
            "active": bool(badge.active),
        } for badge in badges],
        "default_html": story_lib.DEFAULT_STORY_HTML,
        "limits": {
            "steps": story_lib.MAX_STEPS,
            "choices": story_lib.MAX_CHOICES,
        },
    }


@router.get("/stories/{story_id}")
def admin_story_detail(story_id: str,
                       user: models.User = Depends(require_cap("broadcast")),
                       db: Session = Depends(get_db)):
    story = _story_or_404(db, story_id)
    return {"story": story_lib.story_to_admin_dict(db, story, include_steps=True)}


@router.post("/stories")
def admin_save_story(body: StorySaveRequest,
                     user: models.User = Depends(require_cap("broadcast")),
                     db: Session = Depends(get_db)):
    """Create or update a draft story. Published/stopped stories are immutable."""
    story_id = (body.story_id or "").strip()
    if story_id:
        story = _story_or_404(db, story_id)
        if story.status != "draft":
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Published or stopped stories can't be edited - duplicate it to make a new draft",
            )
    else:
        story = models.Story(status="draft", created_by=user.username)

    normalized = _normalize_story_steps(db, story_id, list(body.steps or []))
    _apply_story_fields(db, story, body)
    now = models.utcnow()
    story.updated_at = now
    if not story_id:
        db.add(story)
        db.flush()

    existing = story_lib.steps_for_story(db, story.id)
    existing_by_id = {row.id: row for row in existing}
    keep_ids = {item["id"] for item in normalized}
    for row in existing:
        if row.id not in keep_ids:
            db.delete(row)
    for item in normalized:
        row = existing_by_id.get(item["id"])
        if row is None:
            row = models.StoryStep(id=item["id"], story_id=story.id, created_at=now)
        row.position = item["position"]
        row.name = item["name"]
        row.title = item["title"]
        row.message = item["message"]
        row.html = item["html"]
        row.css = item["css"]
        row.template_id = item["template_id"]
        row.template_name = item["template_name"]
        row.choices = json.dumps(item["choices"])
        row.updated_at = now
        db.add(row)
    db.commit()
    db.refresh(story)
    _audit(db, user, "save_story", target=(story.title or "Untitled story")[:160])
    return {"success": True,
            "story": story_lib.story_to_admin_dict(db, story, include_steps=True)}


@router.post("/stories/{story_id}/publish")
async def admin_publish_story(story_id: str,
                              user: models.User = Depends(require_cap("broadcast")),
                              db: Session = Depends(get_db)):
    story = _story_or_404(db, story_id)
    if story.status != "draft":
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                            detail="Only draft stories can be published")
    steps = story_lib.steps_for_story(db, story.id)
    _validate_story_for_publish(db, story, steps)
    targets = story_lib.story_target_ids(db, story)
    if not targets:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                            detail="No active accounts can receive this story")
    now = models.utcnow()
    story.status = "published"
    story.published_at = now
    story.updated_at = now
    db.commit()
    db.refresh(story)

    online = 0
    for target_id in targets:
        if not manager.is_online(target_id):
            continue
        run = db.query(models.StoryRun).filter(
            models.StoryRun.story_id == story.id,
            models.StoryRun.user_id == target_id,
        ).first()
        payload = story_lib.pending_payload_for(db, story, run)
        if payload is None:
            continue
        online += 1
        await manager.send_to_users(
            [target_id], ws_payload(story_lib.STORY_SHOW, payload))
    _audit(db, user, "publish_story", target=(story.title or "")[:160],
           detail=f"{'everyone' if story.audience != 'users' else str(len(targets)) + ' people'}")
    return {
        "success": True,
        "story": story_lib.story_to_admin_dict(db, story),
        "sent": len(targets),
        "online": online,
    }


@router.post("/stories/{story_id}/stop")
async def admin_stop_story(story_id: str,
                           user: models.User = Depends(require_cap("broadcast")),
                           db: Session = Depends(get_db)):
    story = _story_or_404(db, story_id)
    if story.status != "published":
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                            detail="Only a published story can be stopped")
    targets = story_lib.story_target_ids(db, story)
    story.status = "stopped"
    story.stopped_at = models.utcnow()
    story.updated_at = models.utcnow()
    db.commit()
    db.refresh(story)
    await manager.send_to_users(
        targets,
        ws_payload(story_lib.STORY_STOP,
                   {"action": "stop", "id": story.id, "title": story.title or ""}),
    )
    _audit(db, user, "stop_story", target=(story.title or "")[:160])
    return {"success": True,
            "story": story_lib.story_to_admin_dict(db, story)}


@router.delete("/stories/{story_id}")
async def admin_delete_story(story_id: str,
                             user: models.User = Depends(require_cap("broadcast")),
                             db: Session = Depends(get_db)):
    story = _story_or_404(db, story_id)
    title = story.title or ""
    was_published = story.status == "published"
    targets = story_lib.story_target_ids(db, story) if was_published else []
    _delete_rows(db, models.StoryRun, models.StoryRun.story_id == story.id)
    _delete_rows(db, models.StoryStep, models.StoryStep.story_id == story.id)
    db.delete(story)
    db.commit()
    if was_published:
        await manager.send_to_users(
            targets,
            ws_payload(story_lib.STORY_STOP,
                       {"action": "stop", "id": story_id, "title": title}),
        )
    _audit(db, user, "delete_story", target=title[:160])
    return {"success": True}


@router.get("/stories/{story_id}/analytics")
def admin_story_analytics(story_id: str,
                          user: models.User = Depends(require_cap("broadcast")),
                          db: Session = Depends(get_db)):
    story = _story_or_404(db, story_id)
    return story_lib.analytics_for_story(db, story)


# ---------- user detail ----------

@router.get("/users/{user_id}/detail")
def admin_user_detail(user_id: str,
                      user: models.User = Depends(require_cap("users")),
                      db: Session = Depends(get_db)):
    target = _user_or_404(db, user_id)
    memberships = db.query(models.ServerMember).filter(
        models.ServerMember.user_id == target.id).all()
    roles = {m.server_id: m.role for m in memberships}
    servers = db.query(models.Server).filter(
        models.Server.id.in_(list(roles))).all() if roles else []
    devices = db.query(models.TrustedDevice).filter(
        models.TrustedDevice.user_id == target.id).order_by(
        models.TrustedDevice.created_at.desc()).all()
    global_roles = user_roles(db, target)
    return {
        "user": {
            "id": target.id,
            "username": target.username,
            "email": target.email or "",
            "status": target.status or "offline",
            "presence": presence.effective_status(target),
            "custom_status": target.custom_status or "",
            "deactivated": bool(target.deactivated),
            "is_bot": bool(target.is_bot),
            "superadmin": is_superadmin(target),
            "totp_enabled": bool(getattr(target, "totp_enabled", False)),
            "email_2fa_enabled": bool(getattr(target, "email_2fa_enabled", False)),
            "created_at": serializers.to_iso(target.created_at),
            "last_seen": serializers.to_iso(target.last_seen),
            "ipv4": target.ipv4 or "",
            "ipv6": target.ipv6 or "",
            "ip_last_seen": serializers.to_iso(target.ip_last_seen),
            "ip_source": target.ip_source or "",
            "roles": [{
                "id": role.id,
                "name": role.name,
                "color": role.color or "#00e0ff",
            } for role in global_roles],
            "permissions": sorted(user_permissions(db, target)),
        },
        "servers": [{
            "id": s.id,
            "name": s.name,
            "role": "owner" if s.owner_id == target.id else roles.get(s.id, "member"),
            "is_public": bool(getattr(s, "is_public", False)),
        } for s in servers],
        "devices": [{
            "id": d.id,
            "name": d.name or "",
            "created_at": serializers.to_iso(d.created_at),
            "expires_at": serializers.to_iso(d.expires_at),
            "last_used_at": serializers.to_iso(d.last_used_at),
        } for d in devices],
        "message_count": db.query(models.Message).filter(
            models.Message.author_id == target.id).count(),
        "dm_count": db.query(models.DMParticipant).filter(
            models.DMParticipant.user_id == target.id).count(),
    }


# ---------- server members (admin moderation) ----------

@router.get("/servers/{server_id}/members")
def admin_server_members(server_id: str,
                         user: models.User = Depends(require_cap("servers")),
                         db: Session = Depends(get_db)):
    server = _server_or_404(db, server_id)
    rows = db.query(models.ServerMember).filter(
        models.ServerMember.server_id == server_id).all()
    users_map = {u.id: u for u in db.query(models.User).filter(
        models.User.id.in_([r.user_id for r in rows])).all()} if rows else {}
    out = []
    for r in rows:
        u = users_map.get(r.user_id)
        until = moderation.active_mute_until(r)
        out.append({
            "user_id": r.user_id,
            "username": u.username if u else "?",
            "role": "owner" if r.user_id == server.owner_id else (r.role or "member"),
            "status": (u.status if u else "offline") or "offline",
            "muted_until": serializers.to_iso(until) if until else "",
            "mute_reason": (r.mute_reason or "") if until else "",
            "muted_by": (r.muted_by or "") if until else "",
        })
    out.sort(key=lambda m: (
        0 if m["role"] == "owner" else 1 if m["role"] == "admin" else 2,
        m["username"].lower(),
    ))
    return {"members": out, "owner_id": server.owner_id}


@router.delete("/servers/{server_id}/members/{user_id}")
async def admin_kick_member(server_id: str, user_id: str,
                            user: models.User = Depends(require_cap("servers")),
                            db: Session = Depends(get_db)):
    server = _server_or_404(db, server_id)
    member = db.query(models.ServerMember).filter(
        models.ServerMember.server_id == server_id,
        models.ServerMember.user_id == user_id).first()
    if not member:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND,
                            detail="That user is not a member")
    targets = [r[0] for r in db.query(models.ServerMember.user_id).filter(
        models.ServerMember.server_id == server_id).all()]
    db.delete(member)
    db.commit()
    _audit(db, user, "kick_member", target=f"{user_id} @ {server.name}")
    for uid in set(targets + [user_id]):
        await manager.send_to_user(uid, ws_payload(SERVER_MEMBER_REMOVE, {
            "server_id": server_id,
            "user_id": user_id,
            "reason": "kick",
            "server_name": server.name,
        }))
    return {"success": True}


class AdminBanRequest(BaseModel):
    reason: str = ""


class AdminMuteRequest(BaseModel):
    minutes: int = 10
    reason: str = ""


@router.post("/servers/{server_id}/ban/{user_id}")
async def admin_ban_member(server_id: str, user_id: str,
                           user: models.User = Depends(require_cap("servers")),
                           db: Session = Depends(get_db)):
    server = _server_or_404(db, server_id)
    target = _user_or_404(db, user_id)
    existing = db.query(models.ServerBan).filter(
        models.ServerBan.server_id == server_id,
        models.ServerBan.user_id == user_id).first()
    if not existing:
        db.add(models.ServerBan(server_id=server_id, user_id=user_id,
                                banned_by=user.id))
    targets = [r[0] for r in db.query(models.ServerMember.user_id).filter(
        models.ServerMember.server_id == server_id).all()]
    _delete_rows(db, models.ServerMember,
                 (models.ServerMember.server_id == server_id)
                 & (models.ServerMember.user_id == user_id))
    db.commit()
    _audit(db, user, "ban_member", target=f"{target.username} @ {server.name}")
    for uid in set(targets + [user_id]):
        await manager.send_to_user(uid, ws_payload(SERVER_MEMBER_REMOVE, {
            "server_id": server_id,
            "user_id": user_id,
            "reason": "ban",
            "server_name": server.name,
        }))
    return {"success": True}


@router.delete("/servers/{server_id}/ban/{user_id}")
def admin_unban_member(server_id: str, user_id: str,
                       user: models.User = Depends(require_cap("servers")),
                       db: Session = Depends(get_db)):
    server = _server_or_404(db, server_id)
    _delete_rows(db, models.ServerBan,
                 (models.ServerBan.server_id == server_id)
                 & (models.ServerBan.user_id == user_id))
    db.commit()
    _audit(db, user, "unban_member", target=f"{user_id} @ {server.name}")
    return {"success": True}


@router.post("/servers/{server_id}/mute/{user_id}")
async def admin_mute_member(server_id: str, user_id: str,
                            body: AdminMuteRequest | None = None,
                            user: models.User = Depends(require_cap("servers")),
                            db: Session = Depends(get_db)):
    server = _server_or_404(db, server_id)
    if user_id == server.owner_id and not is_superadmin(user):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                            detail="Only a superadmin can mute the server owner")
    member = db.query(models.ServerMember).filter(
        models.ServerMember.server_id == server_id,
        models.ServerMember.user_id == user_id).first()
    if not member:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND,
                            detail="That user is not a member")
    minutes = max(1, min(int((body.minutes if body else 10) or 10),
                         moderation.MAX_MUTE_MINUTES))
    reason = (body.reason if body else "").strip()[:255]
    until = moderation.set_member_mute(
        member, minutes, reason, f"Admin {user.username}"[:64]
    )
    db.commit()
    _audit(db, user, "mute_member",
           target=f"{user_id} @ {server.name}",
           detail=f"{minutes} min" + (f" — {reason}" if reason else ""))
    await moderation.announce_member_update(server_id, user_id, member, db)
    return {"success": True, "muted_until": serializers.to_iso(until)}


@router.delete("/servers/{server_id}/mute/{user_id}")
async def admin_unmute_member(server_id: str, user_id: str,
                              user: models.User = Depends(require_cap("servers")),
                              db: Session = Depends(get_db)):
    server = _server_or_404(db, server_id)
    member = db.query(models.ServerMember).filter(
        models.ServerMember.server_id == server_id,
        models.ServerMember.user_id == user_id).first()
    if not member:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND,
                            detail="That user is not a member")
    moderation.clear_member_mute(member)
    db.commit()
    _audit(db, user, "unmute_member", target=f"{user_id} @ {server.name}")
    await moderation.announce_member_update(server_id, user_id, member, db)
    return {"success": True}


@router.get("/servers/{server_id}/bans")
def admin_server_bans(server_id: str,
                      user: models.User = Depends(require_cap("servers")),
                      db: Session = Depends(get_db)):
    _server_or_404(db, server_id)
    rows = db.query(models.ServerBan).filter(
        models.ServerBan.server_id == server_id).all()
    usernames = {u.id: u.username for u in db.query(models.User).filter(
        models.User.id.in_([r.user_id for r in rows])).all()} if rows else {}
    return {"bans": [{
        "user_id": r.user_id,
        "username": usernames.get(r.user_id, "?"),
        "created_at": serializers.to_iso(r.created_at),
    } for r in rows]}


# ---------- global roles ----------

_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")


class RoleRequest(BaseModel):
    name: str
    color: str = "#00e0ff"
    permissions: list[str] = []


class RoleUpdateRequest(BaseModel):
    name: str | None = None
    color: str | None = None
    permissions: list[str] | None = None


def _role_or_404(db: Session, role_id: str) -> models.Role:
    role = db.query(models.Role).filter(models.Role.id == role_id).first()
    if not role:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Role not found")
    return role


def _clean_permissions(values: list[str] | None) -> list[str]:
    """Keep only known permission keys, in the canonical UI order."""
    selected = {str(v) for v in (values or [])}
    return [key for key in ROLE_PERMISSIONS if key in selected]


def _clean_color(value: str | None) -> str:
    value = (value or "").strip()
    return value if _COLOR_RE.match(value) else "#00e0ff"


def _role_permissions(role: models.Role) -> list[str]:
    try:
        values = json.loads(role.permissions or "[]")
    except (TypeError, ValueError):
        values = []
    return _clean_permissions(values if isinstance(values, list) else [])


def _role_to_dict(role: models.Role, db: Session) -> dict:
    assignments = db.query(models.UserRole).filter(
        models.UserRole.role_id == role.id).all()
    user_ids = [a.user_id for a in assignments]
    users = db.query(models.User).filter(
        models.User.id.in_(user_ids)).all() if user_ids else []
    user_by_id = {u.id: u for u in users}
    assigned = sorted(
        ({
            "id": a.user_id,
            "username": user_by_id[a.user_id].username if a.user_id in user_by_id else "?",
            "granted_at": serializers.to_iso(a.created_at),
        } for a in assignments),
        key=lambda row: row["username"].lower(),
    )
    return {
        "id": role.id,
        "name": role.name,
        "color": role.color or "#00e0ff",
        "permissions": _role_permissions(role),
        "users": assigned,
        "user_count": len(assigned),
        "created_at": serializers.to_iso(role.created_at),
    }


@router.get("/roles")
def admin_roles(user: models.User = Depends(require_superadmin),
                db: Session = Depends(get_db)):
    roles = db.query(models.Role).order_by(models.Role.name.asc()).all()
    return {
        "roles": [_role_to_dict(role, db) for role in roles],
        "permissions": ROLE_PERMISSIONS,
    }


@router.post("/roles")
def admin_create_role(body: RoleRequest,
                      user: models.User = Depends(require_superadmin),
                      db: Session = Depends(get_db)):
    name = (body.name or "").strip()
    if len(name) < 2 or len(name) > 32:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                            detail="Role name must be 2-32 characters")
    clash = db.query(models.Role).filter(
        func.lower(models.Role.name) == name.lower()).first()
    if clash:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT,
                            detail="A role with that name already exists")
    role = models.Role(
        name=name,
        color=_clean_color(body.color),
        permissions=json.dumps(_clean_permissions(body.permissions)),
        created_by=user.id,
    )
    db.add(role)
    db.commit()
    db.refresh(role)
    _audit(db, user, "create_role", target=role.name,
           detail=",".join(_clean_permissions(body.permissions)))
    return {"success": True, "role": _role_to_dict(role, db)}


@router.patch("/roles/{role_id}")
def admin_update_role(role_id: str, body: RoleUpdateRequest,
                      user: models.User = Depends(require_superadmin),
                      db: Session = Depends(get_db)):
    role = _role_or_404(db, role_id)
    if body.name is not None:
        name = body.name.strip()
        if len(name) < 2 or len(name) > 32:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                                detail="Role name must be 2-32 characters")
        clash = db.query(models.Role).filter(
            func.lower(models.Role.name) == name.lower(),
            models.Role.id != role.id).first()
        if clash:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT,
                                detail="A role with that name already exists")
        role.name = name
    if body.color is not None:
        role.color = _clean_color(body.color)
    if body.permissions is not None:
        role.permissions = json.dumps(_clean_permissions(body.permissions))
    db.commit()
    db.refresh(role)
    _audit(db, user, "update_role", target=role.name,
           detail=",".join(_role_permissions(role)))
    return {"success": True, "role": _role_to_dict(role, db)}


@router.delete("/roles/{role_id}")
def admin_delete_role(role_id: str,
                      user: models.User = Depends(require_superadmin),
                      db: Session = Depends(get_db)):
    role = _role_or_404(db, role_id)
    name = role.name
    _delete_rows(db, models.UserRole, models.UserRole.role_id == role.id)
    db.delete(role)
    db.commit()
    _audit(db, user, "delete_role", target=name)
    return {"success": True}


@router.post("/roles/{role_id}/grant/{user_id}")
async def admin_grant_role(role_id: str, user_id: str,
                           user: models.User = Depends(require_superadmin),
                           db: Session = Depends(get_db)):
    role = _role_or_404(db, role_id)
    target = _user_or_404(db, user_id)
    existing = db.query(models.UserRole).filter(
        models.UserRole.role_id == role.id,
        models.UserRole.user_id == target.id,
    ).first()
    if not existing:
        db.add(models.UserRole(
            role_id=role.id, user_id=target.id, granted_by=user.id))
        db.commit()
        _audit(db, user, "grant_role", target=target.username,
               detail=role.name)
        await notify_user(
            db, target.id, "role",
            f"Role granted: {role.name}",
            "Open the Admin panel to see your new permissions.",
        )
    return {"success": True, "role": _role_to_dict(role, db)}


@router.delete("/roles/{role_id}/grant/{user_id}")
async def admin_revoke_role(role_id: str, user_id: str,
                            user: models.User = Depends(require_superadmin),
                            db: Session = Depends(get_db)):
    role = _role_or_404(db, role_id)
    target = _user_or_404(db, user_id)
    deleted = db.query(models.UserRole).filter(
        models.UserRole.role_id == role.id,
        models.UserRole.user_id == target.id,
    ).delete(synchronize_session=False)
    db.commit()
    if deleted:
        _audit(db, user, "revoke_role", target=target.username,
               detail=role.name)
        await notify_user(
            db, target.id, "role",
            f"Role removed: {role.name}",
            "Your Admin panel permissions were updated.",
        )
    return {"success": True, "removed": bool(deleted)}


# ---------- audit log ----------

@router.get("/audit")
def admin_audit(user: models.User = Depends(require_cap("audit")),
                db: Session = Depends(get_db)):
    rows = db.query(models.AdminAction).order_by(
        models.AdminAction.created_at.desc()).limit(200).all()
    return {"actions": [{
        "id": a.id,
        "admin": a.admin_username or "?",
        "action": a.action,
        "target": a.target or "",
        "detail": a.detail or "",
        "created_at": serializers.to_iso(a.created_at),
    } for a in rows]}


# ---------- backup ----------

@router.get("/backup")
def admin_backup(user: models.User = Depends(require_cap("backup"))):
    """Download a consistent snapshot of the database + uploads as a zip."""
    tmp_dir = tempfile.mkdtemp(prefix="chatapp_backup_")

    def _cleanup():
        shutil.rmtree(tmp_dir, ignore_errors=True)

    try:
        db_copy = os.path.join(tmp_dir, "chat.db")
        src = sqlite3.connect(str(BASE_DIR / "chat.db"))
        try:
            dest = sqlite3.connect(db_copy)
            try:
                src.backup(dest)
            finally:
                dest.close()
        finally:
            src.close()

        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        zip_path = os.path.join(tmp_dir, f"chatapp-backup-{stamp}.zip")
        with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.write(db_copy, "chat.db")
            if UPLOAD_DIR.exists():
                for root, _dirs, files in os.walk(str(UPLOAD_DIR)):
                    for fname in files:
                        full = os.path.join(root, fname)
                        rel = os.path.relpath(full, str(UPLOAD_DIR))
                        zf.write(full, os.path.join("uploads", rel))
    except Exception:
        _cleanup()
        raise

    return FileResponse(
        zip_path,
        filename=f"chatapp-backup-{stamp}.zip",
        media_type="application/zip",
        background=BackgroundTask(_cleanup),
    )


# ---------- community programs (badges, feedback, polls, updates) ----------

class BadgeCreateRequest(BaseModel):
    name: str
    description: str = ""
    color: str = "#00e0ff"
    rarity: str = "common"


class BadgeUpdateRequest(BaseModel):
    name: str | None = None
    description: str | None = None
    color: str | None = None
    rarity: str | None = None
    active: bool | None = None


class FeedbackAdminRequest(BaseModel):
    status: str | None = None
    admin_note: str | None = None


class PollCreateRequest(BaseModel):
    question: str
    description: str = ""
    options: list[str] = []


class PollUpdateRequest(BaseModel):
    active: bool | None = None


class UpdateCreateRequest(BaseModel):
    title: str
    body: str = ""
    week_of: str = ""
    published: bool = False


class UpdatePatchRequest(BaseModel):
    title: str | None = None
    body: str | None = None
    week_of: str | None = None
    published: bool | None = None


def _badge_or_404(db: Session, badge_id: str) -> models.Badge:
    badge = db.query(models.Badge).filter(models.Badge.id == badge_id).first()
    if not badge:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Badge not found")
    return badge


def _badge_name_taken(db: Session, name: str, exclude_id: str = "") -> bool:
    query = db.query(models.Badge).filter(func.lower(models.Badge.name) == name.lower())
    if exclude_id:
        query = query.filter(models.Badge.id != exclude_id)
    return query.first() is not None


def _admin_badge_dict(db: Session, badge: models.Badge) -> dict:
    count = db.query(models.UserBadge).filter(
        models.UserBadge.badge_id == badge.id
    ).count()
    return community_programs.badge_to_dict(
        badge,
        user_count=count,
        holders=community_programs.badge_holders(db, badge.id),
    )


@router.get("/community")
def admin_community(user: models.User = Depends(require_cap("community")),
                    db: Session = Depends(get_db)):
    badges = db.query(models.Badge).order_by(models.Badge.created_at.asc()).all()
    users = db.query(models.User).order_by(models.User.username.asc()).limit(500).all()
    feedback = db.query(models.FeedbackSuggestion).order_by(
        models.FeedbackSuggestion.created_at.desc()
    ).limit(200).all()
    polls = db.query(models.Poll).order_by(models.Poll.created_at.desc()).limit(100).all()
    updates = db.query(models.WeeklyUpdate).order_by(
        models.WeeklyUpdate.created_at.desc()
    ).limit(100).all()
    return {
        "badges": [_admin_badge_dict(db, badge) for badge in badges],
        "users": [{
            "id": row.id,
            "username": row.username,
            "avatar_url": row.avatar_url or "",
            "deactivated": bool(row.deactivated),
        } for row in users],
        "feedback": [community_programs.feedback_to_dict(db, row, user.id) for row in feedback],
        "polls": [community_programs.poll_to_dict(db, row, user.id) for row in polls],
        "updates": [community_programs.update_to_dict(row) for row in updates],
        "categories": community_programs.FEEDBACK_CATEGORIES,
        "statuses": community_programs.FEEDBACK_STATUSES,
        "rarities": sorted(community_programs.RARITIES),
    }


@router.post("/community/badges")
def admin_create_badge(body: BadgeCreateRequest,
                       user: models.User = Depends(require_cap("community")),
                       db: Session = Depends(get_db)):
    name = (body.name or "").strip()
    if len(name) < 2 or len(name) > 40:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                            detail="Badge name must be 2-40 characters")
    if _badge_name_taken(db, name):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT,
                            detail="A badge with that name already exists")
    rarity = (body.rarity or "common").strip().lower()
    if rarity not in community_programs.RARITIES:
        rarity = "common"
    badge = models.Badge(
        name=name,
        description=(body.description or "").strip()[:255],
        color=community_programs._normalize_hex(body.color),
        rarity=rarity,
        kind="manual",
        auto_award=False,
        active=True,
        art_seed=models.gen_id(),
        created_by=user.id,
    )
    community_programs._save_art(badge, badge.art_seed)
    db.add(badge)
    db.commit()
    db.refresh(badge)
    _audit(db, user, "create_badge", target=badge.name)
    return {"success": True, "badge": _admin_badge_dict(db, badge)}


@router.patch("/community/badges/{badge_id}")
def admin_update_badge(badge_id: str, body: BadgeUpdateRequest,
                       user: models.User = Depends(require_cap("community")),
                       db: Session = Depends(get_db)):
    badge = _badge_or_404(db, badge_id)
    if body.name is not None:
        name = body.name.strip()
        if badge.auto_award and name.lower() != badge.name.lower():
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                                detail="Automatic badge names are fixed")
        if len(name) < 2 or len(name) > 40:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                                detail="Badge name must be 2-40 characters")
        if _badge_name_taken(db, name, exclude_id=badge.id):
            raise HTTPException(status_code=status.HTTP_409_CONFLICT,
                                detail="A badge with that name already exists")
        badge.name = name
    if body.description is not None:
        badge.description = body.description.strip()[:255]
    if body.rarity is not None:
        rarity = body.rarity.strip().lower()
        if rarity in community_programs.RARITIES:
            badge.rarity = rarity
    if body.color is not None:
        new_color = community_programs._normalize_hex(body.color)
        if new_color != (badge.color or ""):
            badge.color = new_color
            community_programs._save_art(badge, models.gen_id())
    if body.active is not None:
        badge.active = bool(body.active)
    db.commit()
    db.refresh(badge)
    _audit(db, user, "update_badge", target=badge.name)
    return {"success": True, "badge": _admin_badge_dict(db, badge)}


@router.post("/community/badges/{badge_id}/randomize")
def admin_randomize_badge(badge_id: str,
                          user: models.User = Depends(require_cap("community")),
                          db: Session = Depends(get_db)):
    badge = _badge_or_404(db, badge_id)
    community_programs._save_art(badge, models.gen_id())
    db.commit()
    db.refresh(badge)
    _audit(db, user, "randomize_badge_art", target=badge.name)
    return {"success": True, "badge": _admin_badge_dict(db, badge)}


@router.delete("/community/badges/{badge_id}")
def admin_delete_badge(badge_id: str,
                       user: models.User = Depends(require_cap("community")),
                       db: Session = Depends(get_db)):
    badge = _badge_or_404(db, badge_id)
    if badge.auto_award:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                            detail="Automatic badges can be disabled instead of deleted")
    name = badge.name
    _delete_rows(db, models.UserBadge, models.UserBadge.badge_id == badge.id)
    _delete_rows(db, models.BadgeExclusion,
                 models.BadgeExclusion.badge_id == badge.id)
    db.delete(badge)
    db.commit()
    _audit(db, user, "delete_badge", target=name)
    return {"success": True}


@router.post("/community/badges/{badge_id}/grant/{user_id}")
async def admin_grant_badge(badge_id: str, user_id: str,
                            user: models.User = Depends(require_cap("community")),
                            db: Session = Depends(get_db)):
    badge = _badge_or_404(db, badge_id)
    target = _user_or_404(db, user_id)
    if badge.kind == "early_member":
        claimed = db.query(models.UserBadge).filter(
            models.UserBadge.badge_id == badge.id
        ).count()
        if claimed >= community_programs.EARLY_LIMIT:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                                detail=f"All {community_programs.EARLY_LIMIT} Early Member badges are claimed")
    _delete_rows(db, models.BadgeExclusion,
                 (models.BadgeExclusion.badge_id == badge.id) &
                 (models.BadgeExclusion.user_id == target.id))
    existing = db.query(models.UserBadge).filter(
        models.UserBadge.badge_id == badge.id,
        models.UserBadge.user_id == target.id,
    ).first()
    if not existing:
        db.add(models.UserBadge(
            user_id=target.id, badge_id=badge.id,
            source="admin", granted_by=user.id,
        ))
        db.commit()
        await notify_user(
            db, target.id, "badge",
            f"Badge unlocked: {badge.name}",
            badge.description or "A new badge was added to your profile.",
            data={"badge_id": badge.id},
        )
    _audit(db, user, "grant_badge", target=f"{badge.name} -> {target.username}")
    return {"success": True, "badge": _admin_badge_dict(db, badge)}


@router.delete("/community/badges/{badge_id}/grant/{user_id}")
async def admin_revoke_badge(badge_id: str, user_id: str,
                             user: models.User = Depends(require_cap("community")),
                             db: Session = Depends(get_db)):
    badge = _badge_or_404(db, badge_id)
    target = _user_or_404(db, user_id)
    deleted = db.query(models.UserBadge).filter(
        models.UserBadge.badge_id == badge.id,
        models.UserBadge.user_id == target.id,
    ).delete(synchronize_session=False)
    if deleted and badge.auto_award:
        exists = db.query(models.BadgeExclusion).filter(
            models.BadgeExclusion.badge_id == badge.id,
            models.BadgeExclusion.user_id == target.id,
        ).first()
        if not exists:
            db.add(models.BadgeExclusion(
                badge_id=badge.id, user_id=target.id,
            ))
    db.commit()
    if deleted:
        await notify_user(
            db, target.id, "badge",
            f"Badge removed: {badge.name}",
            "Your profile badges were updated.",
            data={"badge_id": badge.id},
        )
    _audit(db, user, "revoke_badge", target=f"{badge.name} -> {target.username}")
    return {"success": True, "removed": bool(deleted), "badge": _admin_badge_dict(db, badge)}


@router.patch("/community/feedback/{feedback_id}")
async def admin_update_feedback(feedback_id: str, body: FeedbackAdminRequest,
                                user: models.User = Depends(require_cap("community")),
                                db: Session = Depends(get_db)):
    row = db.query(models.FeedbackSuggestion).filter(
        models.FeedbackSuggestion.id == feedback_id
    ).first()
    if not row:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND,
                            detail="Suggestion not found")
    if body.status is not None:
        if body.status not in community_programs.FEEDBACK_STATUSES:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                                detail="Unknown feedback status")
        row.status = body.status
    if body.admin_note is not None:
        row.admin_note = body.admin_note.strip()[:2000]
    row.updated_at = models.utcnow()
    db.commit()
    db.refresh(row)
    await notify_user(
        db, row.user_id, "feedback_update",
        "Your feedback was updated",
        f"{row.title}: {community_programs.FEEDBACK_STATUSES.get(row.status, row.status)}",
        data={"feedback_id": row.id, "status": row.status},
    )
    _audit(db, user, "update_feedback", target=row.title, detail=row.status)
    return {"success": True, "suggestion": community_programs.feedback_to_dict(db, row, user.id)}


@router.delete("/community/feedback/{feedback_id}")
def admin_delete_feedback(feedback_id: str,
                          user: models.User = Depends(require_cap("community")),
                          db: Session = Depends(get_db)):
    row = db.query(models.FeedbackSuggestion).filter(
        models.FeedbackSuggestion.id == feedback_id
    ).first()
    if not row:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND,
                            detail="Suggestion not found")
    title = row.title
    _delete_rows(db, models.FeedbackVote,
                 models.FeedbackVote.feedback_id == row.id)
    db.delete(row)
    db.commit()
    _audit(db, user, "delete_feedback", target=title)
    return {"success": True}


@router.post("/community/polls")
def admin_create_poll(body: PollCreateRequest,
                      user: models.User = Depends(require_cap("community")),
                      db: Session = Depends(get_db)):
    question = (body.question or "").strip()
    if len(question) < 4 or len(question) > 255:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                            detail="Question must be 4-255 characters")
    options = []
    seen = set()
    for raw in body.options or []:
        text = str(raw or "").strip()[:160]
        key = text.lower()
        if text and key not in seen:
            seen.add(key)
            options.append({"id": f"opt-{len(options) + 1}", "text": text})
    if len(options) < 2:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                            detail="A poll needs at least two options")
    if len(options) > 10:
        options = options[:10]
    poll = models.Poll(
        question=question,
        description=(body.description or "").strip()[:2000],
        options=json.dumps(options),
        active=True,
        created_by=user.id,
    )
    db.add(poll)
    db.commit()
    db.refresh(poll)
    _audit(db, user, "create_poll", target=poll.question)
    return {"success": True, "poll": community_programs.poll_to_dict(db, poll, user.id)}


@router.patch("/community/polls/{poll_id}")
def admin_update_poll(poll_id: str, body: PollUpdateRequest,
                      user: models.User = Depends(require_cap("community")),
                      db: Session = Depends(get_db)):
    poll = db.query(models.Poll).filter(models.Poll.id == poll_id).first()
    if not poll:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Poll not found")
    if body.active is not None:
        poll.active = bool(body.active)
        if poll.active:
            poll.closes_at = None
        else:
            poll.closes_at = models.utcnow()
    db.commit()
    db.refresh(poll)
    _audit(db, user, "update_poll", target=poll.question,
           detail="open" if poll.active else "closed")
    return {"success": True, "poll": community_programs.poll_to_dict(db, poll, user.id)}


@router.delete("/community/polls/{poll_id}")
def admin_delete_poll(poll_id: str,
                      user: models.User = Depends(require_cap("community")),
                      db: Session = Depends(get_db)):
    poll = db.query(models.Poll).filter(models.Poll.id == poll_id).first()
    if not poll:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Poll not found")
    question = poll.question
    _delete_rows(db, models.PollVote, models.PollVote.poll_id == poll.id)
    db.delete(poll)
    db.commit()
    _audit(db, user, "delete_poll", target=question)
    return {"success": True}


async def _notify_weekly_update(db: Session, update: models.WeeklyUpdate):
    users = db.query(models.User).filter(
        models.User.deactivated == False  # noqa: E712
    ).limit(1000).all()
    for row in users:
        await notify_user(
            db, row.id, "weekly_update",
            f"Weekly update: {update.title}",
            (update.body or "")[:200],
            data={"update_id": update.id},
        )


@router.post("/community/updates")
async def admin_create_update(body: UpdateCreateRequest,
                              user: models.User = Depends(require_cap("community")),
                              db: Session = Depends(get_db)):
    title = (body.title or "").strip()
    if len(title) < 3 or len(title) > 160:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                            detail="Update title must be 3-160 characters")
    update = models.WeeklyUpdate(
        title=title,
        body=(body.body or "").strip()[:8000],
        week_of=(body.week_of or "").strip()[:32],
        published=bool(body.published),
        published_at=models.utcnow() if body.published else None,
        created_by=user.id,
    )
    db.add(update)
    db.commit()
    db.refresh(update)
    if update.published:
        await _notify_weekly_update(db, update)
    _audit(db, user, "create_weekly_update", target=update.title,
           detail="published" if update.published else "draft")
    return {"success": True, "update": community_programs.update_to_dict(update)}


@router.patch("/community/updates/{update_id}")
async def admin_update_update(update_id: str, body: UpdatePatchRequest,
                              user: models.User = Depends(require_cap("community")),
                              db: Session = Depends(get_db)):
    update = db.query(models.WeeklyUpdate).filter(
        models.WeeklyUpdate.id == update_id
    ).first()
    if not update:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND,
                            detail="Update not found")
    if body.title is not None:
        title = body.title.strip()
        if len(title) < 3 or len(title) > 160:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                                detail="Update title must be 3-160 characters")
        update.title = title
    if body.body is not None:
        update.body = body.body.strip()[:8000]
    if body.week_of is not None:
        update.week_of = body.week_of.strip()[:32]
    became_published = False
    if body.published is not None:
        was_published = bool(update.published)
        update.published = bool(body.published)
        if update.published and not was_published:
            update.published_at = models.utcnow()
            became_published = True
        elif not update.published:
            update.published_at = None
    db.commit()
    db.refresh(update)
    if became_published:
        await _notify_weekly_update(db, update)
    _audit(db, user, "update_weekly_update", target=update.title,
           detail="published" if update.published else "draft")
    return {"success": True, "update": community_programs.update_to_dict(update)}


@router.delete("/community/updates/{update_id}")
def admin_delete_update(update_id: str,
                        user: models.User = Depends(require_cap("community")),
                        db: Session = Depends(get_db)):
    update = db.query(models.WeeklyUpdate).filter(
        models.WeeklyUpdate.id == update_id
    ).first()
    if not update:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND,
                            detail="Update not found")
    title = update.title
    db.delete(update)
    db.commit()
    _audit(db, user, "delete_weekly_update", target=title)
    return {"success": True}
