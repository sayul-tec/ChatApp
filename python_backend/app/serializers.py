"""Convert database models to JSON dicts matching the C++ client's expected format."""
import json
import re
from datetime import datetime

from sqlalchemy.orm import Session

from . import models, presence, shop as shop_store
from .permissions import is_developer

# Same @mention pattern the live chat path uses (ws_handlers.MENTION_RE).
_MENTION_RE = re.compile(r"@([A-Za-z0-9_.\-]{1,64})")


def to_iso(dt: datetime | None) -> str:
    """Format datetime as ISO-8601 with milliseconds and Z suffix (Qt ISODateWithMs compatible)."""
    if dt is None:
        return ""
    if dt.tzinfo is None:
        # Assume stored datetimes are UTC
        return dt.strftime("%Y-%m-%dT%H:%M:%S.") + f"{dt.microsecond // 1000:03d}Z"
    dt = dt.astimezone(dt.tzinfo)
    return dt.strftime("%Y-%m-%dT%H:%M:%S.") + f"{dt.microsecond // 1000:03d}Z"


def user_to_dict(user: models.User, is_friend: bool = False) -> dict:
    return {
        "id": user.id,
        "username": user.username,
        "email": user.email or "",
        "avatar_url": user.avatar_url or "",
        "status": user.status or "offline",
        "custom_status": user.custom_status or "",
        "last_seen": to_iso(user.last_seen),
        "is_bot": bool(user.is_bot),
        "is_developer": is_developer(user),
        "is_blocked": False,
        "is_friend": is_friend,
        "mutual_servers": [],
        "created_at": to_iso(user.created_at),
    }


def public_user(user: models.User) -> dict:
    """User info without private data (for other users).

    The stored status is the user's *chosen* status; what others see also
    depends on whether they are connected (or still inside the disconnect
    grace window) and on whether they chose to appear offline.
    """
    d = user_to_dict(user)
    d.pop("email", None)
    d["status"] = presence.effective_status(user)
    return d


def server_to_dict(server: models.Server, db: Session, viewer_id: str = "") -> dict:
    member_count = db.query(models.ServerMember).filter(
        models.ServerMember.server_id == server.id
    ).count()
    is_member = False
    if viewer_id:
        is_member = db.query(models.ServerMember).filter(
            models.ServerMember.server_id == server.id,
            models.ServerMember.user_id == viewer_id,
        ).first() is not None
    return {
        "id": server.id,
        "name": server.name,
        "description": server.description or "",
        "icon_url": server.icon_url or "",
        "owner_id": server.owner_id,
        "is_member": is_member,
        "member_count": member_count,
        "member_ids": [],
        "roles": [],
        "features": [],
        "verification_level": 0,
        "default_channel_id": "",
        "invite_code": server.invite_code,
        "automod": _json_object(getattr(server, "automod", "{}")),
        "created_at": to_iso(server.created_at),
    }


def _json_object(value, fallback: dict | None = None) -> dict:
    try:
        parsed = json.loads(value or "{}")
    except (TypeError, ValueError):
        parsed = None
    return parsed if isinstance(parsed, dict) else (fallback or {})


def channel_to_dict(channel: models.Channel) -> dict:
    is_thread = channel.type == 4
    return {
        "id": channel.id,
        "server_id": channel.server_id,
        "name": channel.name,
        "topic": channel.topic or "",
        "type": channel.type,
        "position": channel.position,
        "parent_id": channel.parent_id or "",
        "is_thread": is_thread,
        "parent_channel_id": (channel.parent_id or "") if is_thread else "",
        "thread_root_id": (channel.thread_root_id or "") if is_thread else "",
        "thread_archived": bool(channel.thread_archived),
        "thread_locked": bool(channel.thread_locked),
        "is_joined": True,
        "unread_count": 0,
        "mention_count": 0,
        "last_message_id": "",
        "is_pinned": False,
        "nsfw": False,
        "slowmode_seconds": int(getattr(channel, "slowmode_seconds", 0) or 0),
        "created_at": to_iso(channel.created_at),
    }


def _preview_text(message: models.Message | None, fallback: str = "") -> str:
    if not message:
        return fallback
    text = (message.content or "").strip().replace("\n", " ")
    if not text and getattr(message, "attachments", None):
        text = "📎 " + (message.attachments[0].filename or "attachment")
    return (text or fallback)[:160]


def message_author_name(message: models.Message | None) -> str:
    """Display name for a message author, including server bots."""
    if not message:
        return ""
    if getattr(message, "bot_id", ""):
        bot = getattr(message, "bot", None)
        if bot is not None:
            return bot.name or "Bot"
    return message.author.username if message.author else ""


def message_author_avatar(message: models.Message | None) -> str:
    if not message:
        return ""
    if getattr(message, "bot_id", ""):
        bot = getattr(message, "bot", None)
        if bot is not None:
            return bot.avatar_url or ""
    return (message.author.avatar_url or "") if message.author else ""


def message_author_color(message: models.Message | None) -> str:
    if not message or not getattr(message, "bot_id", ""):
        return ""
    bot = getattr(message, "bot", None)
    return (bot.color or "") if bot is not None else ""


def thread_to_dict(channel: models.Channel, db: Session, viewer_id: str = "",
                   viewer_name: str = "") -> dict:
    """Thread metadata for the web client (unread counts are viewer-specific)."""
    root = None
    if channel.thread_root_id:
        root = db.query(models.Message).filter(
            models.Message.id == channel.thread_root_id
        ).first()
    last = db.query(models.Message).filter(
        models.Message.channel_id == channel.id
    ).order_by(models.Message.created_at.desc()).first()
    message_count = db.query(models.Message).filter(
        models.Message.channel_id == channel.id
    ).count()
    author_ids = db.query(models.Message.author_id).filter(
        models.Message.channel_id == channel.id
    ).distinct().all()
    read_at = None
    if viewer_id:
        read = db.query(models.ChannelRead).filter(
            models.ChannelRead.channel_id == channel.id,
            models.ChannelRead.user_id == viewer_id,
        ).first()
        read_at = read.read_at if read else None
    unread_count = 0
    mention_count = 0
    if read_at is not None:
        unread_q = db.query(models.Message).filter(
            models.Message.channel_id == channel.id,
            models.Message.created_at > read_at,
            models.Message.author_id != viewer_id,
        )
        unread_count = unread_q.count()
        if viewer_name:
            mention_count = unread_q.filter(
                models.Message.content.ilike(f"%@{viewer_name}%")
            ).count()
    return {
        "id": channel.id,
        "server_id": channel.server_id,
        "name": channel.name or "Thread",
        "topic": channel.topic or "",
        "parent_channel_id": channel.parent_id or "",
        "root_message_id": channel.thread_root_id or "",
        "root_preview": _preview_text(root, "No messages yet"),
        "root_author": message_author_name(root),
        "message_count": message_count,
        "participant_count": len(author_ids),
        "last_message_id": last.id if last else "",
        "last_message_at": to_iso(last.created_at) if last else to_iso(channel.created_at),
        "last_message_preview": _preview_text(last, "No messages yet"),
        "last_message_author": message_author_name(last),
        "unread_count": unread_count,
        "mention_count": mention_count,
        "archived": bool(channel.thread_archived),
        "locked": bool(channel.thread_locked),
        "created_at": to_iso(channel.created_at),
    }


def thread_summary(channel: models.Channel, db: Session) -> dict:
    """Viewer-independent thread data for live THREAD_UPDATE broadcasts."""
    last = db.query(models.Message).filter(
        models.Message.channel_id == channel.id
    ).order_by(models.Message.created_at.desc()).first()
    message_count = db.query(models.Message).filter(
        models.Message.channel_id == channel.id
    ).count()
    return {
        "id": channel.id,
        "server_id": channel.server_id,
        "name": channel.name or "Thread",
        "parent_channel_id": channel.parent_id or "",
        "root_message_id": channel.thread_root_id or "",
        "message_count": message_count,
        "last_message_id": last.id if last else "",
        "last_message_at": to_iso(last.created_at) if last else to_iso(channel.created_at),
        "last_message_preview": _preview_text(last, "No messages yet"),
        "last_message_author": message_author_name(last),
        "archived": bool(channel.thread_archived),
        "locked": bool(channel.thread_locked),
    }


def reaction_to_dict(reaction_group: dict, viewer_id: str) -> dict:
    return {
        "emoji": reaction_group["emoji"],
        "count": reaction_group["count"],
        "me": viewer_id in reaction_group["user_ids"],
        "user_ids": reaction_group["user_ids"],
    }


def role_badges_for_users(db: Session, user_ids) -> dict[str, list[dict]]:
    """Return {user_id: [{id, name, color}, ...]} for message author badges.

    Roles are global (Admin-panel) roles, not per-server member roles. Querying
    once per message list keeps the message history from doing one query per
    author.
    """
    ids = {uid for uid in (user_ids or []) if uid}
    if not ids:
        return {}
    rows = (
        db.query(models.UserRole.user_id, models.Role)
        .join(models.Role, models.Role.id == models.UserRole.role_id)
        .filter(models.UserRole.user_id.in_(ids))
        .order_by(models.Role.name.asc())
        .all()
    )
    result: dict[str, list[dict]] = {}
    for user_id, role in rows:
        result.setdefault(user_id, []).append({
            "id": role.id,
            "name": role.name,
            "color": role.color or "#00e0ff",
        })
    return result


def message_to_dict(msg: models.Message, db: Session, viewer_id: str = "",
                    for_ws: bool = False, viewer_name: str = "",
                    role_map: dict[str, list[dict]] | None = None,
                    thread_map: dict[str, dict] | None = None,
                    channel_meta: dict | None = None) -> dict:
    author = msg.author
    bot = getattr(msg, "bot", None) if getattr(msg, "bot_id", "") else None
    is_bot = bot is not None
    if is_bot:
        author_id = f"bot:{bot.id}"
        author_name = bot.name or "Bot"
        author_avatar = bot.avatar_url or ""
        author_color = bot.color or "#00e0ff"
        author_roles = []
    else:
        author_id = msg.author_id
        author_name = author.username if author else "Unknown"
        author_avatar = (author.avatar_url or "") if author else ""
        author_color = ""
        if author:
            if role_map is None:
                author_roles = role_badges_for_users(db, [author.id]).get(author.id, [])
            else:
                author_roles = role_map.get(author.id, [])
        else:
            author_roles = []

    if is_bot or not author:
        author_cosmetics = {"plus": False, "frame": "", "accessory": ""}
    else:
        author_cosmetics = shop_store.public_cosmetics(db, author.id)

    protocol_version = int(getattr(msg, "protocol_version", 0) or 0)
    encrypted = protocol_version >= 1
    reply_to_author = ""
    reply_to_content = ""
    if msg.reply_to_id:
        replied = db.query(models.Message).filter(models.Message.id == msg.reply_to_id).first()
        if replied:
            reply_to_author = message_author_name(replied)
            # Never quote plaintext server-side for an encrypted message: the
            # client fills the quote from its locally decrypted cache instead.
            if int(getattr(replied, "protocol_version", 0) or 0) == 0:
                reply_to_content = (replied.content or "")[:120]

    # Group reactions by emoji
    reaction_groups: dict[str, list[str]] = {}
    for r in msg.reactions:
        reaction_groups.setdefault(r.emoji, []).append(r.user_id)
    reactions = [
        reaction_to_dict({"emoji": emoji, "count": len(users), "user_ids": users}, viewer_id)
        for emoji, users in reaction_groups.items()
    ]

    # Did this message @mention the viewer? (Same pattern as the live path,
    # so the highlight also shows up when history is reloaded.)
    mentions = []
    if viewer_name and not encrypted:
        names = {m.group(1).lower() for m in _MENTION_RE.finditer(msg.content or "")}
        if viewer_name.lower() in names:
            mentions = [viewer_name]

    base = {
        "id": msg.id,
        "channel_id": msg.channel_id or "",
        "dm_id": msg.dm_id or "",
        "author_id": author_id,
        "author_name": author_name,
        "author_avatar": author_avatar,
        "author_color": author_color,
        "author_is_bot": is_bot,
        "bot_id": bot.id if is_bot else "",
        "author_roles": author_roles,
        "author_plus": bool(author_cosmetics.get("plus")),
        "author_frame": author_cosmetics.get("frame") or "",
        "author_accessory": author_cosmetics.get("accessory") or "",
        # Encrypted rows never expose server-visible text, even if a buggy
        # writer somehow put text in the legacy column.
        "content": "" if encrypted else (msg.content or ""),
        "protocol_version": protocol_version,
        "sender_device_id": getattr(msg, "sender_device_id", "") or "",
        "created_at": to_iso(msg.created_at),
        "updated_at": to_iso(msg.updated_at) if msg.updated_at else "",
        "edited_at": to_iso(msg.edited_at) if msg.edited_at else "",
        "reply_to_id": msg.reply_to_id or "",
        "reply_to_author": reply_to_author,
        "reply_to_content": reply_to_content,
        "mentions": mentions,
        "reactions": reactions,
        "is_pinned": bool(msg.is_pinned),
        "is_own": (not is_bot) and msg.author_id == viewer_id,
        "type": msg.type or "default",
        "forwarded_from": getattr(msg, "forwarded_from", "") or "",
        "forwarded_from_id": getattr(msg, "forwarded_from_id", "") or "",
        "read_count": 0,
        "thread": (thread_map or {}).get(msg.id) or None,
        "is_thread": bool((channel_meta or {}).get("is_thread")),
        "parent_channel_id": (channel_meta or {}).get("parent_channel_id", ""),
        "thread_root_id": (channel_meta or {}).get("thread_root_id", ""),
        "e2ee": None,
    }

    if encrypted:
        envelopes = sorted(
            list(getattr(msg, "e2ee_envelopes", []) or []),
            key=lambda e: (e.recipient_user_id or "", e.recipient_device_id or ""),
        )
        first_protocol = envelopes[0].protocol if envelopes else "olm_v1"
        base["e2ee"] = {
            "version": 1,
            "protocol": first_protocol or "olm_v1",
            "sender_user_id": msg.author_id or "",
            "sender_device_id": getattr(msg, "sender_device_id", "") or "",
            "message_id": msg.id,
            "sent_at": str(getattr(msg, "e2ee_sent_at", "") or ""),
            "envelopes": [
                {
                    "recipient_user_id": e.recipient_user_id,
                    "recipient_device_id": e.recipient_device_id,
                    "type": int(e.envelope_type or 0),
                    "body": e.ciphertext or "",
                    "signature": e.signature or "",
                }
                for e in envelopes
            ],
        }

    if for_ws:
        # Protocol::MessageInfo: full attachment objects so live messages can
        # render image previews just like history does.
        base["attachments"] = [
            {
                "id": a.id,
                "filename": a.filename,
                "url": a.url,
                "proxy_url": a.url,
                "size": a.size,
                "width": 0,
                "height": 0,
                "duration": float(a.duration or 0),
                "content_type": a.content_type or "",
            }
            for a in msg.attachments
        ]
        base["embeds"] = []
    else:
        # Full Message model format for REST
        if is_bot:
            base["author"] = {
                "id": author_id,
                "username": author_name,
                "email": "",
                "avatar_url": author_avatar,
                "status": "online",
                "custom_status": "Bot",
                "last_seen": "",
                "is_bot": True,
                "is_developer": False,
                "is_blocked": False,
                "is_friend": False,
                "mutual_servers": [],
                "created_at": to_iso(bot.created_at),
            }
        else:
            base["author"] = user_to_dict(author) if author else {}
        base["attachments"] = [
            {
                "id": a.id,
                "filename": a.filename,
                "url": a.url,
                "proxy_url": a.url,
                "size": a.size,
                "width": 0,
                "height": 0,
                "duration": float(a.duration or 0),
                "content_type": a.content_type or "",
            }
            for a in msg.attachments
        ]
        base["embeds"] = []

    return base


def bot_to_dict(bot: models.Bot, db: Session, include_source: bool = True) -> dict:
    """Owner-facing bot record (kept out of normal member payloads)."""
    creator = db.query(models.User).filter(models.User.id == bot.created_by).first()
    channel = None
    if bot.default_channel_id:
        channel = db.query(models.Channel).filter(
            models.Channel.id == bot.default_channel_id
        ).first()
    data = {
        "id": bot.id,
        "server_id": bot.server_id,
        "name": bot.name,
        "description": bot.description or "",
        "enabled": bool(bot.enabled),
        "color": bot.color or "#00e0ff",
        "avatar_url": bot.avatar_url or "",
        "default_channel_id": bot.default_channel_id or "",
        "default_channel_name": (channel.name if channel else ""),
        "created_by": bot.created_by,
        "created_by_username": creator.username if creator else "",
        "created_at": to_iso(bot.created_at),
        "updated_at": to_iso(bot.updated_at),
        "last_run_at": to_iso(bot.last_run_at),
        "last_error": (bot.last_error or "")[:2000],
        "trigger_count": int(bot.trigger_count or 0),
    }
    if include_source:
        data["source"] = bot.source or ""
    return data


def bot_run_to_dict(row: models.BotRunLog) -> dict:
    """Serialize one bot run for the owner's Logs panel."""
    def _json_list(value: str) -> list:
        try:
            parsed = json.loads(value or "[]")
        except (TypeError, ValueError):
            return []
        return parsed if isinstance(parsed, list) else []

    return {
        "id": row.id,
        "bot_id": row.bot_id,
        "server_id": row.server_id,
        "channel_id": row.channel_id or "",
        "message_id": row.message_id or "",
        "trigger_user_id": row.trigger_user_id or "",
        "trigger_username": row.trigger_username or "",
        "content": row.content or "",
        "matched": _json_list(row.matched),
        "actions": _json_list(row.actions),
        "errors": row.errors or "",
        "status": row.status or "ok",
        "duration_ms": int(row.duration_ms or 0),
        "created_at": to_iso(row.created_at),
    }


def dm_to_dict(dm: models.DM, db: Session) -> dict:
    participants = []
    participant_ids = []
    for p in dm.participants:
        if p.user:
            participants.append(public_user(p.user))
            participant_ids.append(p.user_id)

    last_msg = db.query(models.Message).filter(
        models.Message.dm_id == dm.id
    ).order_by(models.Message.created_at.desc()).first()

    return {
        "id": dm.id,
        "is_group": bool(dm.is_group),
        "name": dm.name or "",
        "icon_url": dm.icon_url or "",
        "participant_ids": participant_ids,
        "participants": participants,
        "last_message_id": last_msg.id if last_msg else "",
        "last_message_at": to_iso(last_msg.created_at) if last_msg else "",
        "unread_count": 0,
        "mention_count": 0,
        "created_at": to_iso(dm.created_at),
    }
