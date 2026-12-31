"""WebSocket message dispatcher implementing the ChatApp binary/JSON protocol.

Message types mirror MessageProtocol.h from the C++ client.
"""
import asyncio
import json
import re
import time
from datetime import datetime, timezone

from sqlalchemy import or_
from sqlalchemy.orm import Session

from . import ai_bot, automod, bot_engine, e2ee, models, moderation, presence, serializers
from . import notification_prefs as notif_prefs
from .attachments import collect_attachments, store_attachments
from .database import SessionLocal
from .ws_manager import manager, ws_payload, now_iso
from .voice_rooms import (
    VOICE_JOIN,
    VOICE_LEAVE,
    VOICE_STATE,
    VOICE_SIGNAL,
    handle_voice_message,
)

# ---- Message type constants (mirror MessageProtocol.h) ----
HEARTBEAT = 103
HEARTBEAT_ACK = 104
SERVER_LIST = 300
SERVER_CREATE = 301
SERVER_LEAVE = 305
SERVER_MEMBER_ADD = 307
SERVER_MEMBER_REMOVE = 308
CHANNEL_LIST = 400
CHANNEL_CREATE = 401
CHANNEL_UPDATE = 402
CHANNEL_DELETE = 403
CHANNEL_MESSAGE_SEND = 407
CHANNEL_MESSAGE_UPDATE = 408
CHANNEL_MESSAGE_DELETE = 409
CHANNEL_TYPING_START = 410
CHANNEL_TYPING_STOP = 411
MESSAGE_NEW = 500
MESSAGE_UPDATE = 501
MESSAGE_DELETE = 502
MESSAGE_REACTION_ADD = 505
MESSAGE_REACTION_REMOVE = 506
MESSAGE_SEARCH = 509
THREAD_CREATE = 520
THREAD_UPDATE = 521
THREAD_DELETE = 522
DM_LIST = 600
DM_CREATE = 601
DM_SEND = 604
DM_TYPING_START = 605
DM_TYPING_STOP = 606
DM_READ = 607
# AI assistant ("scion") - questions go to the local OpenCode CLI, answers come
# back to the asking user only (never stored, never broadcast).
AI_ASK = 810
AI_ANSWER = 811
# Call signaling (WebRTC) - the server relays these between users.
CALL_INVITE = 800
CALL_ACCEPT = 801
CALL_DECLINE = 802
CALL_END = 803
CALL_SDP = 804
CALL_ICE = 805
CALL_STATE = 806
USER_SEARCH = 702
USER_PRESENCE = 703
NOTIFICATION = 900
ERROR = 999


def utcnow():
    return datetime.now(timezone.utc).replace(tzinfo=None)


# ---------- helpers ----------

def _server_member_ids(db: Session, server_id: str) -> list[str]:
    rows = db.query(models.ServerMember.user_id).filter(
        models.ServerMember.server_id == server_id
    ).all()
    return [r[0] for r in rows]


def _channel_server_id(db: Session, channel_id: str) -> str:
    ch = db.query(models.Channel).filter(models.Channel.id == channel_id).first()
    return ch.server_id if ch else ""


def _channel_meta(channel: models.Channel | None) -> dict:
    if not channel or channel.type != 4:
        return {"is_thread": False, "parent_channel_id": "", "thread_root_id": ""}
    return {
        "is_thread": True,
        "parent_channel_id": channel.parent_id or "",
        "thread_root_id": channel.thread_root_id or "",
    }


def _dm_participant_ids(db: Session, dm_id: str) -> list[str]:
    rows = db.query(models.DMParticipant.user_id).filter(
        models.DMParticipant.dm_id == dm_id
    ).all()
    return [r[0] for r in rows]


def _is_server_member(db: Session, server_id: str, user_id: str) -> bool:
    return db.query(models.ServerMember).filter(
        models.ServerMember.server_id == server_id,
        models.ServerMember.user_id == user_id,
    ).first() is not None


def _member_for(db: Session, server_id: str, user_id: str):
    return db.query(models.ServerMember).filter(
        models.ServerMember.server_id == server_id,
        models.ServerMember.user_id == user_id,
    ).first()


def _mute_detail(member) -> str:
    until = moderation.active_mute_until(member)
    if not until:
        return ""
    detail = f"You are muted until {until.strftime('%Y-%m-%d %H:%M UTC')}"
    reason = (getattr(member, "mute_reason", "") or "").strip()
    if reason:
        detail += f" ({reason})"
    return detail


def _get_message_in_channel(db: Session, message_id: str):
    return db.query(models.Message).filter(models.Message.id == message_id).first()


def _reaction_group_for(db: Session, message_id: str, emoji: str) -> dict:
    rows = db.query(models.Reaction).filter(
        models.Reaction.message_id == message_id,
        models.Reaction.emoji == emoji,
    ).all()
    return {
        "emoji": emoji,
        "count": len(rows),
        "user_ids": [r.user_id for r in rows],
    }


# ---------- @mentions ----------

MENTION_RE = re.compile(r"@([A-Za-z0-9_.\-]{1,64})")


def _mentioned_users(db: Session, content: str, candidate_ids: list[str]) -> list[models.User]:
    """Users mentioned with @name among the people who can see this chat."""
    names = {m.group(1).lower() for m in MENTION_RE.finditer(content or "")}
    if not names or not candidate_ids:
        return []
    users = db.query(models.User).filter(models.User.id.in_(candidate_ids)).all()
    return [u for u in users if u.username.lower() in names]


async def notify_user(
    db: Session,
    user_id: str,
    kind: str,
    title: str,
    body: str = "",
    data: dict | None = None,
    push: bool = True,
) -> models.Notification:
    """Store a notification row and live-deliver it over the socket (type 900)."""
    note = models.Notification(
        user_id=user_id,
        type=kind,
        title=title,
        body=(body or "")[:2000],
        data=json.dumps(data or {}),
    )
    db.add(note)
    db.commit()
    db.refresh(note)
    payload = {
        "notification_id": note.id,
        "kind": kind,
        "title": title,
        "body": note.body or "",
        "created_at": serializers.to_iso(note.created_at),
        "push": bool(push),
    }
    payload.update(data or {})
    await manager.send_to_user(user_id, ws_payload(NOTIFICATION, payload))
    if push:
        # Deliver to subscribed devices even when a socket is open.  The page
        # handles foreground notifications and the service worker suppresses
        # its own toast if a focused ChatApp window is already showing it.
        from . import push as push_mod
        asyncio.create_task(push_mod.send_push_to_user(
            user_id, title, note.body or "", payload,
        ))
    return note


async def _notify_message(
    db: Session,
    author: models.User,
    content: str,
    message_id: str,
    candidate_ids: list[str],
    mentioned: list[models.User],
    *,
    channel_id: str = "",
    dm_id: str = "",
    server_id: str = "",
    where: str = "",
    channel: models.Channel | None = None,
):
    """Create notifications for everyone whose preferences allow this message."""
    if not candidate_ids:
        return
    mentioned_ids = {u.id for u in mentioned}
    users = db.query(models.User).filter(models.User.id.in_(candidate_ids)).all()
    thread_id = channel.id if channel and channel.type == 4 else ""
    thread_parent_id = channel.parent_id if thread_id else ""
    thread_name = channel.name if thread_id else ""
    thread_root_id = channel.thread_root_id if thread_id else ""
    body = (content or "").strip() or "sent an attachment"
    for u in users:
        if u.id == author.id or u.deactivated:
            continue
        allowed, effective, reason = notif_prefs.notification_decision(
            notif_prefs.parse_prefs(u),
            content,
            u.id in mentioned_ids,
            server_id=server_id,
            channel_id=channel_id,
            dm_id=dm_id,
        )
        if not allowed:
            continue
        if reason == "mention":
            title = f"{author.username} mentioned you in {where or 'a chat'}"
        elif reason == "keyword":
            title = f"{author.username} posted a keyword alert in {where or 'a chat'}"
        else:
            title = f"{author.username} in {where or 'a chat'}"
        await notify_user(
            db, u.id, reason, title, body[:200],
            data={
                "from_user_id": author.id,
                "from_username": author.username,
                "channel_id": channel_id,
                "dm_id": dm_id,
                "server_id": server_id,
                "message_id": message_id,
                "thread_id": thread_id,
                "thread_parent_id": thread_parent_id,
                "thread_name": thread_name,
                "thread_root_id": thread_root_id,
            },
            push=effective["push"],
        )


async def _reply(user, mtype: int, payload: dict, request_id: str):
    await manager.send_to_user(user.id, ws_payload(mtype, payload, request_id))


async def _ack(user, mtype: int, request_id: str, **extra):
    await manager.send_to_user(user.id, ws_payload(mtype, {"success": True, **extra}, request_id))


async def _error(user, request_id: str, code: str, message: str):
    await manager.send_to_user(user.id, ws_payload(ERROR, {"code": code, "message": message}, request_id))


# ---- scion: /ai bridge to the local OpenCode CLI ----

_AI_LAST_ASK: dict[str, float] = {}
AI_COOLDOWN_SECONDS = 10.0
AI_MAX_QUESTION = 1500


async def _handle_ai_ask(user, payload: dict, request_id: str):
    """Run one OpenCode question for this user; only the asker gets the answer."""
    question = (payload.get("question") or "").strip()
    if not question:
        await _reply(user, AI_ANSWER, {
            "ok": False, "question": "",
            "error": "Ask me something — usage: /ai <question>",
        }, request_id)
        return
    if len(question) > AI_MAX_QUESTION:
        await _reply(user, AI_ANSWER, {
            "ok": False, "question": question[:200],
            "error": f"Question is too long (max {AI_MAX_QUESTION} characters).",
        }, request_id)
        return
    now = time.monotonic()
    last = _AI_LAST_ASK.get(user.id, 0.0)
    if now - last < AI_COOLDOWN_SECONDS:
        wait = AI_COOLDOWN_SECONDS - (now - last)
        await _reply(user, AI_ANSWER, {
            "ok": False, "question": question,
            "error": f"Give me a second — try again in {wait:.0f}s.",
        }, request_id)
        return
    _AI_LAST_ASK[user.id] = now
    if len(_AI_LAST_ASK) > 2000:  # keep the rate-limit table small
        _AI_LAST_ASK.clear()
        _AI_LAST_ASK[user.id] = now
    started = time.monotonic()
    try:
        answer = await ai_bot.ask(question)
        await _reply(user, AI_ANSWER, {
            "ok": True, "question": question, "answer": answer,
            "elapsed_ms": int((time.monotonic() - started) * 1000),
        }, request_id)
    except Exception as exc:
        await _reply(user, AI_ANSWER, {
            "ok": False, "question": question,
            "error": str(exc) or "OpenCode could not answer right now.",
        }, request_id)


# ---------- main dispatcher ----------

async def handle_ws_message(user: models.User, raw: str):
    try:
        data = json.loads(raw)
    except (ValueError, TypeError):
        return

    mtype = int(data.get("type", 0) or 0)
    request_id = str(data.get("request_id", "") or "")
    payload = data.get("payload") or {}
    if not isinstance(payload, dict):
        payload = {}

    db = SessionLocal()
    try:
        await _dispatch(user, mtype, payload, request_id, db)
    except Exception:  # keep the socket alive, never leak internal details
        await _error(user, request_id, "INTERNAL", "Internal server error")
    finally:
        db.close()


async def _dispatch(user: models.User, mtype: int, payload: dict, request_id: str, db: Session):
    if mtype == HEARTBEAT:
        await _reply(user, HEARTBEAT_ACK, {"alive": True}, request_id)
        return

    if mtype == SERVER_LIST:
        memberships = db.query(models.ServerMember.server_id).filter(
            models.ServerMember.user_id == user.id
        ).all()
        server_ids = [m[0] for m in memberships]
        servers = db.query(models.Server).filter(models.Server.id.in_(server_ids)).all() if server_ids else []
        await _reply(user, SERVER_LIST, {
            "servers": [serializers.server_to_dict(s, db, user.id) for s in servers]
        }, request_id)
        return

    if mtype == SERVER_CREATE:
        name = (payload.get("name") or "").strip() or "New Server"
        server = models.Server(
            name=name,
            description=payload.get("description") or "",
            icon_url=payload.get("icon") or "",
            owner_id=user.id,
        )
        db.add(server)
        db.flush()
        db.add(models.ServerMember(server_id=server.id, user_id=user.id, role="owner"))
        # Default channel
        db.add(models.Channel(server_id=server.id, name="general", type=0, position=0))
        db.commit()
        db.refresh(server)
        await _reply(user, SERVER_CREATE, serializers.server_to_dict(server, db, user.id), request_id)
        return

    if mtype == SERVER_LEAVE:
        server_id = payload.get("server_id", "")
        server = db.query(models.Server).filter(models.Server.id == server_id).first()
        db.query(models.ServerMember).filter(
            models.ServerMember.server_id == server_id,
            models.ServerMember.user_id == user.id,
        ).delete()
        db.commit()
        member_ids = _server_member_ids(db, server_id)
        payload = {"server_id": server_id, "user_id": user.id, "reason": "leave"}
        if server:
            payload["server_name"] = server.name
        await manager.send_to_users(member_ids, ws_payload(SERVER_MEMBER_REMOVE, payload))
        await _ack(user, SERVER_LEAVE, request_id, server_id=server_id)
        return

    if mtype == CHANNEL_LIST:
        server_id = payload.get("server_id", "")
        channels = db.query(models.Channel).filter(
            models.Channel.server_id == server_id,
            models.Channel.type != 4,
        ).order_by(models.Channel.position).all()
        await _reply(user, CHANNEL_LIST, {
            "server_id": server_id,
            "channels": [serializers.channel_to_dict(c) for c in channels],
        }, request_id)
        return

    if mtype == CHANNEL_CREATE:
        server_id = payload.get("server_id", "")
        if not _is_server_member(db, server_id, user.id):
            await _error(user, request_id, "FORBIDDEN", "Not a member of this server")
            return
        channel_type = int(payload.get("type", 0) or 0)
        if channel_type == 4:
            await _error(user, request_id, "INVALID", "Threads are created from a message")
            return
        channel = models.Channel(
            server_id=server_id,
            name=(payload.get("name") or "new-channel").strip().lower().replace(" ", "-"),
            type=channel_type,
            topic=payload.get("topic") or "",
            position=db.query(models.Channel).filter(models.Channel.server_id == server_id).count(),
        )
        db.add(channel)
        db.commit()
        db.refresh(channel)
        channel_d = serializers.channel_to_dict(channel)
        # Broadcast to other server members
        await manager.send_to_users(
            _server_member_ids(db, server_id),
            ws_payload(CHANNEL_CREATE, channel_d),
            exclude=user.id,
        )
        await _reply(user, CHANNEL_CREATE, channel_d, request_id)
        return

    if mtype == CHANNEL_MESSAGE_SEND:
        channel_id = payload.get("channel_id", "")
        content = payload.get("content") or ""
        reply_to = payload.get("reply_to") or ""
        channel = db.query(models.Channel).filter(models.Channel.id == channel_id).first()
        server_id = channel.server_id if channel else ""
        if not server_id or not _is_server_member(db, server_id, user.id):
            await _error(user, request_id, "FORBIDDEN", "Cannot post to this channel")
            return
        member = _member_for(db, server_id, user.id)
        mute_detail = _mute_detail(member)
        if mute_detail:
            await _error(user, request_id, "MUTED", mute_detail)
            return
        remaining = automod.slowmode_remaining(db, channel, user, member)
        if remaining:
            await _error(user, request_id, "SLOWMODE",
                         f"Slow mode: wait {remaining}s before posting again")
            return
        server = db.query(models.Server).filter(
            models.Server.id == server_id
        ).first()
        allowed, detail = automod.check_message(db, server, channel, user, content)
        if not allowed:
            await _error(user, request_id, "AUTOMOD", detail)
            return
        attachments = collect_attachments(payload)
        if not content.strip() and not attachments:
            await _error(user, request_id, "EMPTY", "Message content is empty")
            return
        msg = models.Message(
            channel_id=channel_id,
            author_id=user.id,
            content=content,
            reply_to_id=reply_to,
        )
        db.add(msg)
        db.commit()
        db.refresh(msg)
        store_attachments(db, msg.id, attachments)
        db.refresh(msg)
        mentioned = _mentioned_users(db, content, _server_member_ids(db, server_id))
        msg_d = serializers.message_to_dict(
            msg, db, user.id, for_ws=True, channel_meta=_channel_meta(channel)
        )
        msg_d["mentions"] = [u.username for u in mentioned]
        member_ids = _server_member_ids(db, server_id)
        await manager.send_to_users(member_ids, ws_payload(MESSAGE_NEW, msg_d))
        await _reply(user, CHANNEL_MESSAGE_SEND, {"success": True, "message_id": msg.id}, request_id)
        where = f"#{channel.name}" if channel else "a channel"
        if channel and channel.type == 4:
            parent = db.query(models.Channel).filter(
                models.Channel.id == channel.parent_id
            ).first()
            if parent:
                where = f"thread {channel.name} in #{parent.name}"
            await manager.send_to_users(member_ids, ws_payload(THREAD_UPDATE, {
                "thread": serializers.thread_summary(channel, db),
                "channel_id": channel.parent_id or "",
                "message_id": channel.thread_root_id or "",
            }))
        await _notify_message(
            db, user, content, msg.id, member_ids, mentioned,
            channel_id=channel_id,
            server_id=server_id,
            where=where,
            channel=channel,
        )
        bot_engine.schedule_message(msg.id)
        return

    if mtype == CHANNEL_MESSAGE_UPDATE:
        message_id = payload.get("message_id", "")
        content = payload.get("content") or ""
        msg = _get_message_in_channel(db, message_id)
        if not msg:
            await _error(user, request_id, "NOT_FOUND", "Message not found")
            return
        if msg.author_id != user.id:
            await _error(user, request_id, "FORBIDDEN", "You can only edit your own messages")
            return
        if int(getattr(msg, "protocol_version", 0) or 0) >= 1:
            await _error(user, request_id, "E2EE_IMMUTABLE",
                         "End-to-end encrypted messages can't be edited on the server.")
            return
        channel = db.query(models.Channel).filter(
            models.Channel.id == (msg.channel_id or "")
        ).first()
        server_id = _channel_server_id(db, msg.channel_id or "")
        if server_id:
            mute_detail = _mute_detail(_member_for(db, server_id, user.id))
            if mute_detail:
                await _error(user, request_id, "MUTED", mute_detail)
                return
        msg.content = content
        msg.edited_at = utcnow()
        msg.updated_at = utcnow()
        db.commit()
        db.refresh(msg)
        msg_d = serializers.message_to_dict(
            msg, db, user.id, for_ws=True, channel_meta=_channel_meta(channel)
        )
        targets = _server_member_ids(db, server_id) if msg.channel_id else _dm_participant_ids(db, msg.dm_id or "")
        await manager.send_to_users(targets, ws_payload(MESSAGE_UPDATE, msg_d))
        if channel and channel.type == 4:
            await manager.send_to_users(targets, ws_payload(THREAD_UPDATE, {
                "thread": serializers.thread_summary(channel, db),
                "channel_id": channel.parent_id or "",
                "message_id": channel.thread_root_id or "",
            }))
        await _reply(user, CHANNEL_MESSAGE_UPDATE, {"success": True}, request_id)
        return

    if mtype == CHANNEL_MESSAGE_DELETE:
        message_id = payload.get("message_id", "")
        msg = _get_message_in_channel(db, message_id)
        if not msg:
            await _error(user, request_id, "NOT_FOUND", "Message not found")
            return
        if msg.author_id != user.id:
            await _error(user, request_id, "FORBIDDEN", "You can only delete your own messages")
            return
        channel_id = msg.channel_id or ""
        dm_id = msg.dm_id or ""
        server_id = _channel_server_id(db, channel_id) if channel_id else ""
        channel = db.query(models.Channel).filter(
            models.Channel.id == channel_id
        ).first() if channel_id else None
        # SQLite foreign keys are not enforced on older databases, so remove
        # per-device ciphertext rows explicitly before deleting the message.
        db.query(models.E2EEMessageEnvelope).filter(
            models.E2EEMessageEnvelope.message_id == message_id
        ).delete(synchronize_session=False)
        db.delete(msg)
        db.commit()
        targets = _server_member_ids(db, server_id) if channel_id else _dm_participant_ids(db, dm_id)
        await manager.send_to_users(targets, ws_payload(MESSAGE_DELETE, {
            "message_id": message_id,
            "channel_id": channel_id,
            "dm_id": dm_id,
        }))
        if channel and channel.type == 4:
            await manager.send_to_users(targets, ws_payload(THREAD_UPDATE, {
                "thread": serializers.thread_summary(channel, db),
                "channel_id": channel.parent_id or "",
                "message_id": channel.thread_root_id or "",
            }))
        await _reply(user, CHANNEL_MESSAGE_DELETE, {"success": True}, request_id)
        return

    if mtype == MESSAGE_REACTION_ADD:
        message_id = payload.get("message_id", "")
        emoji = payload.get("emoji", "")
        msg = _get_message_in_channel(db, message_id)
        if not msg or not emoji:
            await _error(user, request_id, "NOT_FOUND", "Message or emoji missing")
            return
        existing = db.query(models.Reaction).filter(
            models.Reaction.message_id == message_id,
            models.Reaction.user_id == user.id,
            models.Reaction.emoji == emoji,
        ).first()
        if not existing:
            db.add(models.Reaction(message_id=message_id, user_id=user.id, emoji=emoji))
            db.commit()
        group = _reaction_group_for(db, message_id, emoji)
        server_id = _channel_server_id(db, msg.channel_id or "")
        targets = _server_member_ids(db, server_id) if msg.channel_id else _dm_participant_ids(db, msg.dm_id or "")
        await manager.send_to_users(targets, ws_payload(MESSAGE_REACTION_ADD, {
            "message_id": message_id,
            "emoji": emoji,
            "reaction": {"emoji": emoji, "count": group["count"], "me": False, "user_ids": group["user_ids"]},
            "user_id": user.id,
        }))
        await _reply(user, MESSAGE_REACTION_ADD, {"success": True}, request_id)
        return

    if mtype == MESSAGE_REACTION_REMOVE:
        message_id = payload.get("message_id", "")
        emoji = payload.get("emoji", "")
        msg = _get_message_in_channel(db, message_id)
        if not msg or not emoji:
            await _error(user, request_id, "NOT_FOUND", "Message or emoji missing")
            return
        db.query(models.Reaction).filter(
            models.Reaction.message_id == message_id,
            models.Reaction.user_id == user.id,
            models.Reaction.emoji == emoji,
        ).delete()
        db.commit()
        server_id = _channel_server_id(db, msg.channel_id or "")
        targets = _server_member_ids(db, server_id) if msg.channel_id else _dm_participant_ids(db, msg.dm_id or "")
        await manager.send_to_users(targets, ws_payload(MESSAGE_REACTION_REMOVE, {
            "message_id": message_id,
            "emoji": emoji,
            "user_id": user.id,
            "reaction": _reaction_group_for(db, message_id, emoji),
        }))
        await _reply(user, MESSAGE_REACTION_REMOVE, {"success": True}, request_id)
        return

    if mtype == MESSAGE_SEARCH:
        channel_id = payload.get("channel_id", "")
        query = (payload.get("query") or "").strip()
        limit = int(payload.get("limit", 50) or 50)
        limit = max(1, min(limit, 100))
        q = db.query(models.Message)
        if channel_id:
            q = q.filter(models.Message.channel_id == channel_id)
        else:
            # Global search: every channel of my servers + every DM I'm in.
            my_servers = [m[0] for m in db.query(models.ServerMember.server_id).filter(
                models.ServerMember.user_id == user.id
            ).all()]
            chan_ids = [c[0] for c in db.query(models.Channel.id).filter(
                models.Channel.server_id.in_(my_servers)
            ).all()] if my_servers else []
            my_dm_ids = [r[0] for r in db.query(models.DMParticipant.dm_id).filter(
                models.DMParticipant.user_id == user.id
            ).all()]
            conds = []
            if chan_ids:
                conds.append(models.Message.channel_id.in_(chan_ids))
            if my_dm_ids:
                conds.append(models.Message.dm_id.in_(my_dm_ids))
            if not conds:
                await _reply(user, MESSAGE_SEARCH, {"messages": []}, request_id)
                return
            q = q.filter(or_(*conds))
        if query:
            q = q.filter(models.Message.content.ilike(f"%{query}%"))
        msgs = q.order_by(models.Message.created_at.desc()).limit(limit).all()
        results = []
        channel_cache: dict[str, models.Channel | None] = {}
        for m in msgs:
            channel = None
            if m.channel_id:
                if m.channel_id not in channel_cache:
                    channel_cache[m.channel_id] = db.query(models.Channel).filter(
                        models.Channel.id == m.channel_id
                    ).first()
                channel = channel_cache[m.channel_id]
            d = serializers.message_to_dict(
                m, db, user.id, for_ws=True, viewer_name=user.username,
                channel_meta=_channel_meta(channel),
            )
            if m.channel_id:
                d["server_id"] = channel.server_id if channel else ""
            results.append(d)
        await _reply(user, MESSAGE_SEARCH, {"messages": results}, request_id)
        return

    if mtype == CHANNEL_TYPING_START or mtype == CHANNEL_TYPING_STOP:
        channel_id = payload.get("channel_id", "")
        server_id = _channel_server_id(db, channel_id)
        targets = _server_member_ids(db, server_id) if server_id else []
        await manager.send_to_users(targets, ws_payload(mtype, {
            "channel_id": channel_id,
            "user_id": user.id,
            "username": user.username,
        }), exclude=user.id)
        return

    if mtype == DM_LIST:
        rows = db.query(models.DMParticipant.dm_id).filter(
            models.DMParticipant.user_id == user.id
        ).all()
        dm_ids = [r[0] for r in rows]
        dms = db.query(models.DM).filter(models.DM.id.in_(dm_ids)).all() if dm_ids else []
        await _reply(user, DM_LIST, {
            "dms": [serializers.dm_to_dict(d, db) for d in dms]
        }, request_id)
        return

    if mtype == DM_CREATE:
        other_id = payload.get("user_id", "")
        if not other_id or other_id == user.id:
            await _error(user, request_id, "INVALID", "Invalid user")
            return

        # Find existing 1:1 DM
        my_dms = [r[0] for r in db.query(models.DMParticipant.dm_id).filter(
            models.DMParticipant.user_id == user.id
        ).all()]
        existing = None
        for dm_id in my_dms:
            parts = _dm_participant_ids(db, dm_id)
            if len(parts) == 2 and other_id in parts:
                existing = db.query(models.DM).filter(models.DM.id == dm_id).first()
                break

        if existing is None:
            dm = models.DM()
            db.add(dm)
            db.flush()
            db.add(models.DMParticipant(dm_id=dm.id, user_id=user.id))
            db.add(models.DMParticipant(dm_id=dm.id, user_id=other_id))
            db.commit()
            db.refresh(dm)
            dm_d = serializers.dm_to_dict(dm, db)
            # Notify the other participant
            await manager.send_to_user(other_id, ws_payload(DM_CREATE, dm_d))
        else:
            dm_d = serializers.dm_to_dict(existing, db)

        await _reply(user, DM_CREATE, dm_d, request_id)
        return

    if mtype == DM_SEND:
        dm_id = payload.get("dm_id", "")
        participants = _dm_participant_ids(db, dm_id)
        if user.id not in participants:
            await _error(user, request_id, "FORBIDDEN", "Not a participant of this DM")
            return
        try:
            msg = e2ee.store_encrypted_dm_message(db, user, dm_id, payload)
        except e2ee.E2EEError as exc:
            await _error(user, request_id, exc.code, exc.message)
            return
        msg_d = serializers.message_to_dict(msg, db, user.id, for_ws=True)
        msg_d["mentions"] = []
        await manager.send_to_users(participants, ws_payload(MESSAGE_NEW, msg_d))
        await _reply(user, DM_SEND, {"success": True, "message_id": msg.id}, request_id)
        # The notification body is generic: no plaintext and no ciphertext is
        # ever put into push/notification payloads for encrypted DMs.
        await _notify_message(
            db, user, "New encrypted message", msg.id, participants, [],
            dm_id=dm_id,
            where="a direct message",
        )
        return

    if mtype == DM_TYPING_START or mtype == DM_TYPING_STOP:
        dm_id = payload.get("dm_id", "") or payload.get("channel_id", "")
        participants = _dm_participant_ids(db, dm_id)
        if not dm_id or user.id not in participants:
            await _error(user, request_id, "FORBIDDEN", "Not a participant of this DM")
            return
        out_type = CHANNEL_TYPING_START if mtype == DM_TYPING_START else CHANNEL_TYPING_STOP
        await manager.send_to_users(participants, ws_payload(out_type, {
            "channel_id": dm_id,
            "dm_id": dm_id,
            "user_id": user.id,
            "username": user.username,
        }), exclude=user.id)
        return

    if mtype in (VOICE_JOIN, VOICE_LEAVE, VOICE_STATE, VOICE_SIGNAL):
        await handle_voice_message(user, mtype, payload, request_id, db)
        return

    if mtype in (CALL_INVITE, CALL_ACCEPT, CALL_DECLINE, CALL_END,
                 CALL_SDP, CALL_ICE, CALL_STATE):
        to_user_id = str(payload.get("to_user_id") or "")
        if not to_user_id or to_user_id == user.id:
            await _error(user, request_id, "INVALID", "Invalid call target")
            return
        target = db.query(models.User).filter(models.User.id == to_user_id).first()
        if not target:
            await _error(user, request_id, "NOT_FOUND", "User not found")
            return
        out = {k: v for k, v in payload.items() if k != "to_user_id"}
        out["from_user_id"] = user.id
        out["from_username"] = user.username
        delivered = manager.is_online(to_user_id)
        await manager.send_to_user(to_user_id, ws_payload(mtype, out))
        if mtype == CALL_INVITE:
            await _reply(user, CALL_INVITE, {
                "delivered": delivered,
                "reason": "" if delivered else "offline",
                "call_id": payload.get("call_id", ""),
            }, request_id)
        return

    if mtype == AI_ASK:
        await _handle_ai_ask(user, payload, request_id)
        return

    if mtype == USER_SEARCH:
        query = (payload.get("query") or "").strip()
        q = db.query(models.User)
        if query:
            q = q.filter(models.User.username.ilike(f"%{query}%"))
        users = q.limit(25).all()
        await _reply(user, USER_SEARCH, {
            "users": [serializers.public_user(u) for u in users]
        }, request_id)
        return

    if mtype == USER_PRESENCE:
        # "offline" is a manual choice to appear offline; it is stored as
        # "invisible" so the chosen status survives reconnects. The server,
        # not the client, decides when someone is actually offline.
        db_user = db.query(models.User).filter(models.User.id == user.id).first()
        if not db_user:
            await _error(user, request_id, "NOT_FOUND", "User not found")
            return
        db_user.status = presence.normalize_status(payload.get("status"))
        db_user.custom_status = payload.get("custom_status") or db_user.custom_status or ""
        db_user.last_seen = utcnow()
        db.commit()
        db.refresh(db_user)
        user_d = serializers.public_user(db_user)
        await manager.send_to_users(
            [uid for uid in manager.online_user_ids() if uid != db_user.id],
            ws_payload(USER_PRESENCE, {"user": user_d}),
        )
        await _reply(user, USER_PRESENCE, {"success": True}, request_id)
        return

    # Unknown/unsupported
    await _error(user, request_id, "UNSUPPORTED", f"Message type {mtype} is not supported")


async def notify_presence(user: models.User, online: bool):
    """Broadcast a presence change to all connected users.

    The stored status is the user's chosen status and is never overwritten by
    connect/disconnect events (legacy "offline" rows are repaired on connect).
    Whether they appear offline is computed from the live connection state.
    """
    db = SessionLocal()
    try:
        db_user = db.query(models.User).filter(models.User.id == user.id).first()
        if not db_user:
            return
        if online:
            db_user.status = presence.normalize_stored_status(db_user.status)
        db_user.last_seen = utcnow()
        db.commit()
        db.refresh(db_user)
        user_d = serializers.public_user(db_user)
    finally:
        db.close()

    await manager.send_to_users(
        [uid for uid in manager.online_user_ids() if uid != user.id],
        ws_payload(USER_PRESENCE, {"user": user_d}),
    )
