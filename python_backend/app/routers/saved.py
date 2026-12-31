"""Saved messages and message forwarding."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ..database import get_db
from ..deps import get_current_user
from .. import automod, bot_engine, models, serializers
from ..attachments import store_attachments
from ..ws_manager import manager, ws_payload
from ..ws_handlers import MESSAGE_NEW, _notify_message
from .channels import _channel_meta, _check_send_limits

router = APIRouter(tags=["saved"])


class ForwardRequest(BaseModel):
    target_type: str
    target_id: str


def _message_or_404(db: Session, message_id: str) -> models.Message:
    msg = db.query(models.Message).filter(models.Message.id == message_id).first()
    if not msg:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND,
                            detail="Message not found")
    return msg


def _can_view(db: Session, user: models.User, msg: models.Message) -> bool:
    if msg.channel_id:
        channel = db.query(models.Channel).filter(
            models.Channel.id == msg.channel_id
        ).first()
        if not channel:
            return False
        member = db.query(models.ServerMember).filter(
            models.ServerMember.server_id == channel.server_id,
            models.ServerMember.user_id == user.id,
        ).first()
        return member is not None
    if msg.dm_id:
        return db.query(models.DMParticipant).filter(
            models.DMParticipant.dm_id == msg.dm_id,
            models.DMParticipant.user_id == user.id,
        ).first() is not None
    return False


def _source_label(db: Session, msg: models.Message) -> str:
    if msg.channel_id:
        channel = db.query(models.Channel).filter(
            models.Channel.id == msg.channel_id
        ).first()
        if not channel:
            return "another chat"
        server = db.query(models.Server).filter(
            models.Server.id == channel.server_id
        ).first()
        label = "#" + (channel.name or "channel")
        if server:
            label += " · " + (server.name or "server")
        return label[:255]
    if msg.dm_id:
        dm = db.query(models.DM).filter(models.DM.id == msg.dm_id).first()
        if not dm:
            return "a direct message"
        if dm.name:
            return ("DM: " + dm.name)[:255]
        others = db.query(models.User.username).join(
            models.DMParticipant,
            models.DMParticipant.user_id == models.User.id,
        ).filter(
            models.DMParticipant.dm_id == dm.id,
            models.DMParticipant.user_id != msg.author_id,
        ).all()
        names = ", ".join(row[0] for row in others if row[0])
        return ("DM with " + names if names else "a direct message")[:255]
    return "another chat"


@router.get("/saved")
def list_saved(
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    rows = db.query(models.SavedMessage).filter(
        models.SavedMessage.user_id == user.id
    ).order_by(models.SavedMessage.saved_at.desc()).limit(200).all()
    out = []
    changed = False
    for row in rows:
        msg = db.query(models.Message).filter(
            models.Message.id == row.message_id
        ).first()
        if not msg or not _can_view(db, user, msg):
            db.delete(row)
            changed = True
            continue
        item = serializers.message_to_dict(
            msg, db, user.id, viewer_name=user.username,
            channel_meta=_channel_meta(
                db.query(models.Channel).filter(
                    models.Channel.id == msg.channel_id
                ).first() if msg.channel_id else None
            ),
        )
        item["saved_at"] = serializers.to_iso(row.saved_at)
        item["source_label"] = _source_label(db, msg)
        item["source_message_id"] = msg.id
        item["server_id"] = (
            db.query(models.Channel.server_id).filter(
                models.Channel.id == msg.channel_id
            ).scalar() if msg.channel_id else ""
        ) or ""
        item["channel_name"] = (
            db.query(models.Channel.name).filter(
                models.Channel.id == msg.channel_id
            ).scalar() if msg.channel_id else ""
        ) or ""
        out.append(item)
    if changed:
        db.commit()
    return {"messages": out}


@router.post("/saved/{message_id}")
def save_message(
    message_id: str,
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    msg = _message_or_404(db, message_id)
    if not _can_view(db, user, msg):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN,
                            detail="You cannot access that message")
    if int(getattr(msg, "protocol_version", 0) or 0) >= 1:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="End-to-end encrypted messages can't be saved on the server.",
        )
    existing = db.query(models.SavedMessage).filter(
        models.SavedMessage.user_id == user.id,
        models.SavedMessage.message_id == message_id,
    ).first()
    if not existing:
        db.add(models.SavedMessage(user_id=user.id, message_id=message_id))
        db.commit()
    return {"success": True, "saved": True}


@router.delete("/saved/{message_id}")
def unsave_message(
    message_id: str,
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    db.query(models.SavedMessage).filter(
        models.SavedMessage.user_id == user.id,
        models.SavedMessage.message_id == message_id,
    ).delete(synchronize_session=False)
    db.commit()
    return {"success": True, "saved": False}


@router.post("/messages/{message_id}/forward")
async def forward_message(
    message_id: str,
    body: ForwardRequest,
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    source = _message_or_404(db, message_id)
    if not _can_view(db, user, source):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN,
                            detail="You cannot access that message")
    target_type = (body.target_type or "").strip().lower()
    target_id = (body.target_id or "").strip()
    if target_type not in {"channel", "dm"} or not target_id:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                            detail="Choose a channel or direct message")
    if int(getattr(source, "protocol_version", 0) or 0) >= 1:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="End-to-end encrypted messages can't be forwarded by the server.",
        )
    if target_type == "dm":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Direct messages require end-to-end encryption; forwarding into DMs is not supported.",
        )
    if target_type == "channel":
        target = db.query(models.Channel).filter(
            models.Channel.id == target_id
        ).first()
        if not target:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND,
                                detail="Channel not found")
        _check_send_limits(db, target, user)
        server = db.query(models.Server).filter(
            models.Server.id == target.server_id
        ).first()
        allowed, detail = automod.check_message(
            db, server, target, user, source.content or "",
        )
        if not allowed:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=detail)
        target_ids = [r[0] for r in db.query(models.ServerMember.user_id).filter(
            models.ServerMember.server_id == target.server_id
        ).all()]
        channel_id, dm_id = target.id, ""
        meta = _channel_meta(target)
        where = f"#{target.name}"
        server_id = target.server_id
    else:
        target = db.query(models.DM).filter(models.DM.id == target_id).first()
        if not target:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND,
                                detail="Direct message not found")
        target_ids = [r[0] for r in db.query(models.DMParticipant.user_id).filter(
            models.DMParticipant.dm_id == target_id
        ).all()]
        if user.id not in target_ids:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN,
                                detail="You are not part of that conversation")
        channel_id, dm_id = "", target.id
        meta = None
        where = "a direct message"
        server_id = ""

    if not source.content.strip() and not source.attachments:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                            detail="That message has nothing to forward")

    forwarded = models.Message(
        channel_id=channel_id or None,
        dm_id=dm_id or None,
        author_id=user.id,
        content=source.content or "",
        forwarded_from=_source_label(db, source),
        forwarded_from_id=source.id,
    )
    db.add(forwarded)
    db.commit()
    db.refresh(forwarded)
    if source.attachments:
        store_attachments(db, forwarded.id, [
            {
                "filename": a.filename,
                "url": a.url,
                "size": a.size,
                "content_type": a.content_type,
                "duration": a.duration,
            }
            for a in source.attachments
        ])
        db.refresh(forwarded)

    payload = serializers.message_to_dict(
        forwarded, db, user.id, for_ws=True,
        channel_meta=meta,
    )
    payload["mentions"] = []
    await manager.send_to_users(target_ids, ws_payload(MESSAGE_NEW, payload))
    await _notify_message(
        db, user, forwarded.content or "", forwarded.id, target_ids, [],
        channel_id=channel_id,
        dm_id=dm_id,
        server_id=server_id,
        where=where,
        channel=target if target_type == "channel" else None,
    )
    if target_type == "channel":
        bot_engine.schedule_message(forwarded.id)
    return {
        "success": True,
        "message": serializers.message_to_dict(
            forwarded, db, user.id, viewer_name=user.username,
            channel_meta=meta,
        ),
        "target_type": target_type,
        "target_id": target_id,
    }
