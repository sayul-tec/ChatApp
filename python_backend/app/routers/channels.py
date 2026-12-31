from fastapi import APIRouter, Depends, HTTPException, UploadFile, File, status
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ..database import get_db
from ..deps import get_current_user
from ..permissions import is_superadmin
from .. import models, serializers, sudo as sudo_mod, bot_engine, moderation, automod, voice_rooms
from ..attachments import collect_attachments, store_attachments
from ..config import UPLOAD_DIR, MAX_UPLOAD_SIZE
from ..ws_manager import manager, ws_payload
from ..ws_handlers import DM_READ, THREAD_CREATE, THREAD_UPDATE

router = APIRouter(prefix="/channels", tags=["channels"])


class UpdateChannelRequest(BaseModel):
    name: str | None = None
    topic: str | None = None
    position: int | None = None
    slowmode_seconds: int | None = None


class SendMessageRequest(BaseModel):
    content: str = ""
    reply_to: str | None = ""
    mentions: list[str] | None = None
    # Legacy singular attachment is still accepted by the WS/REST helpers.
    attachment: dict | None = None
    attachments: list[dict] | None = None


class EditMessageRequest(BaseModel):
    content: str


class ReactionRequest(BaseModel):
    emoji: str


class CreateThreadRequest(BaseModel):
    name: str | None = ""


def _channel_or_404(db: Session, channel_id: str) -> models.Channel:
    channel = db.query(models.Channel).filter(models.Channel.id == channel_id).first()
    if not channel:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Channel not found")
    return channel


def _require_can_send(db: Session, channel: models.Channel,
                      user: models.User) -> models.ServerMember | None:
    """Enforce membership and the slow-mode/mute state for a channel."""
    member = db.query(models.ServerMember).filter(
        models.ServerMember.server_id == channel.server_id,
        models.ServerMember.user_id == user.id,
    ).first()
    if not member and not is_superadmin(user):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN,
                            detail="Not a member of this server")
    if member:
        until = moderation.active_mute_until(member)
        if until:
            reason = (member.mute_reason or "").strip()
            detail = f"You are muted until {until.strftime('%Y-%m-%d %H:%M UTC')}"
            if reason:
                detail += f" ({reason})"
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN,
                                detail=detail)
    return member


def _require_channel_manager(db: Session, channel: models.Channel,
                             user: models.User) -> None:
    server = db.query(models.Server).filter(
        models.Server.id == channel.server_id
    ).first()
    member = db.query(models.ServerMember).filter(
        models.ServerMember.server_id == channel.server_id,
        models.ServerMember.user_id == user.id,
    ).first()
    if is_superadmin(user) or (server and server.owner_id == user.id):
        return
    if member and member.role == "admin":
        return
    raise HTTPException(status_code=status.HTTP_403_FORBIDDEN,
                        detail="Only the server owner or a moderator can change this channel")


def _check_send_limits(db: Session, channel: models.Channel,
                       user: models.User) -> models.ServerMember | None:
    """Membership, mute, slow mode and auto-mod checks for a new message."""
    member = _require_can_send(db, channel, user)
    remaining = automod.slowmode_remaining(db, channel, user, member)
    if remaining:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"Slow mode: wait {remaining}s before posting again",
            headers={"Retry-After": str(remaining)},
        )
    return member


def _channel_meta(channel: models.Channel | None) -> dict:
    if not channel or channel.type != 4:
        return {"is_thread": False, "parent_channel_id": "", "thread_root_id": ""}
    return {
        "is_thread": True,
        "parent_channel_id": channel.parent_id or "",
        "thread_root_id": channel.thread_root_id or "",
    }


def _server_member_ids(db: Session, server_id: str) -> list[str]:
    rows = db.query(models.ServerMember.user_id).filter(
        models.ServerMember.server_id == server_id
    ).all()
    return [r[0] for r in rows]


def _thread_map(db: Session, channel: models.Channel, user: models.User) -> dict[str, dict]:
    """Threads attached to messages in this channel, keyed by root message id."""
    if channel.type == 4:
        return {}
    rows = db.query(models.Channel).filter(
        models.Channel.server_id == channel.server_id,
        models.Channel.type == 4,
        models.Channel.parent_id == channel.id,
    ).all()
    return {
        t.thread_root_id: serializers.thread_to_dict(t, db, user.id, user.username)
        for t in rows if t.thread_root_id
    }


@router.patch("/{channel_id}")
def update_channel(
    channel_id: str,
    body: UpdateChannelRequest,
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    channel = _channel_or_404(db, channel_id)
    _require_channel_manager(db, channel, user)
    if body.name is not None and body.name.strip():
        channel.name = body.name.strip().lower().replace(" ", "-")
    if body.topic is not None:
        channel.topic = body.topic
    if body.position is not None:
        channel.position = body.position
    if body.slowmode_seconds is not None:
        channel.slowmode_seconds = max(0, min(int(body.slowmode_seconds), 3600))
    db.commit()
    db.refresh(channel)
    return serializers.channel_to_dict(channel)


@router.delete("/{channel_id}")
async def delete_channel(
    channel_id: str,
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    channel = _channel_or_404(db, channel_id)
    server = db.query(models.Server).filter(models.Server.id == channel.server_id).first()
    if not server or (server.owner_id != user.id and not is_superadmin(user)):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Only the server owner can delete channels")
    await voice_rooms.clear_channel(channel_id, reason="channel_deleted")
    server_id = channel.server_id
    db.delete(channel)
    db.commit()
    member_ids = [
        r[0] for r in db.query(models.ServerMember.user_id)
        .filter(models.ServerMember.server_id == server_id).all()
    ]
    if member_ids:
        await manager.send_to_users(
            member_ids,
            ws_payload(403, {"channel_id": channel_id, "server_id": server_id}),
            exclude=user.id,
        )
    return {"success": True}


@router.post("/{channel_id}/messages/{message_id}/thread")
async def create_thread(
    channel_id: str,
    message_id: str,
    body: CreateThreadRequest | None = None,
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Create (or return) a thread rooted at a message."""
    channel = _channel_or_404(db, channel_id)
    if channel.type == 4:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                            detail="Threads cannot be nested")
    msg = db.query(models.Message).filter(
        models.Message.id == message_id,
        models.Message.channel_id == channel_id,
    ).first()
    if not msg:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Message not found")

    existing = db.query(models.Channel).filter(
        models.Channel.server_id == channel.server_id,
        models.Channel.type == 4,
        models.Channel.thread_root_id == message_id,
    ).first()
    if existing:
        return serializers.thread_to_dict(existing, db, user.id, user.username)

    requested_name = (body.name if body else "") or ""
    snippet = " ".join((msg.content or "").split())[:80]
    name = (requested_name.strip() or snippet or "Thread")[:128]
    thread = models.Channel(
        server_id=channel.server_id,
        name=name,
        type=4,
        parent_id=channel.id,
        thread_root_id=message_id,
        position=0,
    )
    db.add(thread)
    db.commit()
    db.refresh(thread)

    # Everyone who can see the channel starts with the thread marked read;
    # replies after this point become unread for them.
    member_ids = _server_member_ids(db, channel.server_id)
    existing_reads = {r[0] for r in db.query(models.ChannelRead.user_id).filter(
        models.ChannelRead.channel_id == thread.id
    ).all()}
    now = models.utcnow()
    for uid in member_ids:
        if uid not in existing_reads:
            db.add(models.ChannelRead(channel_id=thread.id, user_id=uid, read_at=now))
    db.commit()

    thread_d = serializers.thread_to_dict(thread, db, user.id, user.username)
    await manager.send_to_users(
        member_ids,
        ws_payload(THREAD_CREATE, {
            "thread": thread_d,
            "channel_id": channel.id,
            "message_id": message_id,
        }),
    )
    return thread_d


@router.get("/{channel_id}/threads")
def list_threads(
    channel_id: str,
    include_archived: bool = False,
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Active threads for a channel (or for a thread's parent channel)."""
    channel = _channel_or_404(db, channel_id)
    parent_id = channel.parent_id if channel.type == 4 else channel.id
    q = db.query(models.Channel).filter(
        models.Channel.server_id == channel.server_id,
        models.Channel.type == 4,
        models.Channel.parent_id == parent_id,
    )
    if not include_archived:
        q = q.filter(models.Channel.thread_archived == False)  # noqa: E712
    threads = [serializers.thread_to_dict(t, db, user.id, user.username)
               for t in q.all()]
    threads.sort(key=lambda t: t.get("last_message_at") or t.get("created_at") or "",
                 reverse=True)
    return {"parent_channel_id": parent_id, "threads": threads}


@router.get("/{channel_id}/thread")
def get_thread(
    channel_id: str,
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    channel = _channel_or_404(db, channel_id)
    if channel.type != 4:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Thread not found")
    return serializers.thread_to_dict(channel, db, user.id, user.username)


@router.get("/{channel_id}/messages")
def get_messages(
    channel_id: str,
    limit: int = 100,
    before: str = "",
    anchor: str = "",
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    channel = _channel_or_404(db, channel_id)
    chat_key = sudo_mod.chat_key_channel(channel_id)
    sudo_mod.require_chat_access(user, db, chat_key)
    limit = max(1, min(limit, 200))
    q = db.query(models.Message).filter(models.Message.channel_id == channel_id)
    cleared = sudo_mod.cleared_at_for(db, user.id, chat_key)
    if cleared is not None:
        q = q.filter(models.Message.created_at > cleared)
    if before:
        ref = db.query(models.Message).filter(models.Message.id == before).first()
        if ref:
            q = q.filter(models.Message.created_at < ref.created_at)
    if anchor:
        ref = db.query(models.Message).filter(models.Message.id == anchor).first()
        if ref:
            q = q.filter(models.Message.created_at <= ref.created_at)
    msgs = q.order_by(models.Message.created_at.desc()).limit(limit).all()
    msgs.reverse()
    role_map = serializers.role_badges_for_users(db, [m.author_id for m in msgs])
    threads = _thread_map(db, channel, user)
    meta = _channel_meta(channel)
    read_rows = db.query(models.ChannelRead).filter(
        models.ChannelRead.channel_id == channel_id
    ).all()
    read_times = [
        (r.user_id, r.read_at) for r in read_rows if r.read_at is not None
    ]
    messages = []
    for m in msgs:
        item = serializers.message_to_dict(
            m, db, user.id, viewer_name=user.username,
            role_map=role_map, thread_map=threads, channel_meta=meta,
        )
        # Read counts are only meaningful for messages the viewer wrote.
        item["read_count"] = sum(
            1 for uid, read_at in read_times
            if uid != m.author_id and read_at >= m.created_at
        )
        messages.append(item)
    return {
        "messages": messages,
        "reads": [
            {
                "user_id": r.user_id,
                "last_message_id": r.last_message_id or "",
                "read_at": serializers.to_iso(r.read_at),
            }
            for r in read_rows
        ],
    }


class MarkReadRequest(BaseModel):
    message_id: str = ""


@router.post("/{channel_id}/read")
async def mark_channel_read(
    channel_id: str,
    body: MarkReadRequest | None = None,
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Mark this channel as read and broadcast the read receipt."""
    channel = _channel_or_404(db, channel_id)
    msg_id = (body.message_id if body else "") or ""
    if not msg_id:
        latest = db.query(models.Message).filter(
            models.Message.channel_id == channel_id
        ).order_by(models.Message.created_at.desc()).first()
        msg_id = latest.id if latest else ""
    row = db.query(models.ChannelRead).filter(
        models.ChannelRead.channel_id == channel_id,
        models.ChannelRead.user_id == user.id,
    ).first()
    previous_read_at = row.read_at if row else None
    if row:
        if msg_id:
            row.last_message_id = msg_id
        row.read_at = models.utcnow()
    else:
        row = models.ChannelRead(channel_id=channel_id, user_id=user.id,
                                 last_message_id=msg_id)
        db.add(row)
    db.commit()
    db.refresh(row)
    await manager.send_to_users(
        _server_member_ids(db, channel.server_id),
        ws_payload(DM_READ, {
            "channel_id": channel_id,
            "server_id": channel.server_id,
            "user_id": user.id,
            "username": user.username,
            "message_id": row.last_message_id or "",
            "read_at": serializers.to_iso(row.read_at),
            "previous_read_at": serializers.to_iso(previous_read_at),
        }),
    )
    return {"success": True}


@router.post("/{channel_id}/messages")
async def send_message(
    channel_id: str,
    body: SendMessageRequest,
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    channel = _channel_or_404(db, channel_id)
    _check_send_limits(db, channel, user)
    server = db.query(models.Server).filter(
        models.Server.id == channel.server_id
    ).first()
    allowed, detail = automod.check_message(
        db, server, channel, user, body.content or "",
    )
    if not allowed:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=detail)
    attachments = collect_attachments(body.model_dump())
    if not body.content.strip() and not attachments:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Message content is empty")
    msg = models.Message(
        channel_id=channel_id,
        author_id=user.id,
        content=body.content,
        reply_to_id=body.reply_to or "",
    )
    db.add(msg)
    db.commit()
    db.refresh(msg)
    store_attachments(db, msg.id, attachments)
    db.refresh(msg)
    result = serializers.message_to_dict(
        msg, db, user.id, viewer_name=user.username,
        channel_meta=_channel_meta(channel),
    )
    bot_engine.schedule_message(msg.id)
    return result


@router.patch("/{channel_id}/messages/{message_id}")
def edit_message(
    channel_id: str,
    message_id: str,
    body: EditMessageRequest,
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    msg = db.query(models.Message).filter(
        models.Message.id == message_id,
        models.Message.channel_id == channel_id,
    ).first()
    if not msg:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Message not found")
    if msg.author_id != user.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="You can only edit your own messages")
    channel = _channel_or_404(db, channel_id)
    _require_can_send(db, channel, user)
    msg.content = body.content
    msg.edited_at = models.utcnow()
    msg.updated_at = models.utcnow()
    db.commit()
    db.refresh(msg)
    return serializers.message_to_dict(
        msg, db, user.id, viewer_name=user.username,
        channel_meta=_channel_meta(channel),
    )


@router.delete("/{channel_id}/messages/{message_id}")
def delete_message(
    channel_id: str,
    message_id: str,
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    msg = db.query(models.Message).filter(
        models.Message.id == message_id,
        models.Message.channel_id == channel_id,
    ).first()
    if not msg:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Message not found")
    if msg.author_id != user.id and not is_superadmin(user):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="You can only delete your own messages")
    db.query(models.E2EEMessageEnvelope).filter(
        models.E2EEMessageEnvelope.message_id == message_id
    ).delete(synchronize_session=False)
    db.delete(msg)
    db.commit()
    return {"success": True}


@router.post("/{channel_id}/messages/{message_id}/pin")
def pin_message(
    channel_id: str,
    message_id: str,
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    msg = db.query(models.Message).filter(
        models.Message.id == message_id,
        models.Message.channel_id == channel_id,
    ).first()
    if not msg:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Message not found")
    msg.is_pinned = True
    db.commit()
    return {"success": True}


@router.delete("/{channel_id}/messages/{message_id}/pin")
def unpin_message(
    channel_id: str,
    message_id: str,
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    msg = db.query(models.Message).filter(
        models.Message.id == message_id,
        models.Message.channel_id == channel_id,
    ).first()
    if not msg:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Message not found")
    msg.is_pinned = False
    db.commit()
    return {"success": True}


@router.get("/{channel_id}/pins")
def get_pins(
    channel_id: str,
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    channel = _channel_or_404(db, channel_id)
    sudo_mod.require_chat_access(user, db, sudo_mod.chat_key_channel(channel_id))
    msgs = db.query(models.Message).filter(
        models.Message.channel_id == channel_id,
        models.Message.is_pinned == True,  # noqa: E712
    ).order_by(models.Message.created_at.desc()).all()
    role_map = serializers.role_badges_for_users(db, [m.author_id for m in msgs])
    meta = _channel_meta(channel)
    return {"messages": [
        serializers.message_to_dict(m, db, user.id, viewer_name=user.username,
                                    role_map=role_map, channel_meta=meta)
        for m in msgs
    ]}


@router.get("/{channel_id}/messages/search")
def search_messages(
    channel_id: str,
    q: str = "",
    limit: int = 50,
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    limit = max(1, min(limit, 100))
    channel = _channel_or_404(db, channel_id)
    query = db.query(models.Message).filter(models.Message.channel_id == channel_id)
    if q.strip():
        query = query.filter(models.Message.content.ilike(f"%{q.strip()}%"))
    msgs = query.order_by(models.Message.created_at.desc()).limit(limit).all()
    role_map = serializers.role_badges_for_users(db, [m.author_id for m in msgs])
    meta = _channel_meta(channel)
    return {"messages": [
        serializers.message_to_dict(m, db, user.id, viewer_name=user.username,
                                    role_map=role_map, channel_meta=meta)
        for m in msgs
    ]}


@router.post("/{channel_id}/clear")
def clear_chat(
    channel_id: str,
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Hide this chat's whole history for me (needs the 2FA window open)."""
    _channel_or_404(db, channel_id)
    sudo_mod.require_sudo(user)
    chat_key = sudo_mod.chat_key_channel(channel_id)
    row = db.query(models.ChatClear).filter(
        models.ChatClear.user_id == user.id,
        models.ChatClear.chat_key == chat_key,
    ).first()
    if row:
        row.cleared_at = models.utcnow()
    else:
        db.add(models.ChatClear(user_id=user.id, chat_key=chat_key))
    db.commit()
    return {"success": True}


@router.post("/{channel_id}/messages/{message_id}/reactions")
def add_reaction(
    channel_id: str,
    message_id: str,
    body: ReactionRequest,
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    msg = db.query(models.Message).filter(
        models.Message.id == message_id,
        models.Message.channel_id == channel_id,
    ).first()
    if not msg:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Message not found")
    if not body.emoji.strip():
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Emoji is required")

    existing = db.query(models.Reaction).filter(
        models.Reaction.message_id == message_id,
        models.Reaction.user_id == user.id,
        models.Reaction.emoji == body.emoji,
    ).first()
    if not existing:
        db.add(models.Reaction(message_id=message_id, user_id=user.id, emoji=body.emoji))
        db.commit()

    rows = db.query(models.Reaction).filter(
        models.Reaction.message_id == message_id,
        models.Reaction.emoji == body.emoji,
    ).all()
    return {
        "emoji": body.emoji,
        "count": len(rows),
        "me": True,
        "user_ids": [r.user_id for r in rows],
    }


@router.delete("/{channel_id}/messages/{message_id}/reactions/{emoji}")
def remove_reaction(
    channel_id: str,
    message_id: str,
    emoji: str,
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    db.query(models.Reaction).filter(
        models.Reaction.message_id == message_id,
        models.Reaction.user_id == user.id,
        models.Reaction.emoji == emoji,
    ).delete()
    db.commit()
    return {"success": True}


@router.get("/{channel_id}/messages/{message_id}/reactions")
def get_reactions(
    channel_id: str,
    message_id: str,
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    rows = db.query(models.Reaction).filter(models.Reaction.message_id == message_id).all()
    groups: dict[str, list[str]] = {}
    for r in rows:
        groups.setdefault(r.emoji, []).append(r.user_id)
    return {
        "reactions": [
            {
                "emoji": emoji,
                "count": len(users),
                "me": user.id in users,
                "user_ids": users,
            }
            for emoji, users in groups.items()
        ]
    }


@router.post("/{channel_id}/files")
async def upload_file(
    channel_id: str,
    file: UploadFile = File(...),
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    _channel_or_404(db, channel_id)
    from .uploads import validate_upload_bytes
    import secrets as _secrets
    data = await file.read(MAX_UPLOAD_SIZE + 1)
    if len(data) > MAX_UPLOAD_SIZE:
        raise HTTPException(status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, detail="File too large (max 25 MB)")
    info = validate_upload_bytes(file.filename or "file", data,
                                 file.content_type or "",
                                 max_bytes=MAX_UPLOAD_SIZE)
    stored_name = _secrets.token_hex(12) + info["suffix"]
    dest = UPLOAD_DIR / stored_name
    dest.write_bytes(data)

    url = f"/uploads/{stored_name}"
    # Create a message carrying the attachment
    msg = models.Message(channel_id=channel_id, author_id=user.id, content="")
    db.add(msg)
    db.flush()
    attachment = models.Attachment(
        message_id=msg.id,
        filename=info["filename"],
        url=url,
        size=len(data),
        content_type=info["content_type"],
    )
    db.add(attachment)
    db.commit()
    db.refresh(attachment)

    return {
        "id": attachment.id,
        "message_id": msg.id,
        "filename": attachment.filename,
        "url": attachment.url,
        "size": attachment.size,
        "content_type": attachment.content_type,
    }
