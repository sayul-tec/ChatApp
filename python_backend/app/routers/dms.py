from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ..database import get_db
from ..deps import get_current_user
from .. import e2ee, models, serializers, sudo as sudo_mod
from ..attachments import collect_attachments, store_attachments
from ..ws_manager import manager, ws_payload

router = APIRouter(prefix="/dms", tags=["dms"])

DM_READ = 607


class CreateDMRequest(BaseModel):
    user_id: str


class SendDMMessageRequest(BaseModel):
    # Legacy plaintext fields are accepted only so the endpoint can reject
    # them with a clear E2EE error instead of silently accepting plaintext.
    content: str = ""
    reply_to: str | None = ""
    attachment: dict | None = None
    attachments: list[dict] | None = None
    protocol: str = ""
    message_id: str = ""
    sender_device_id: str = ""
    sent_at: str | int = ""
    envelopes: list[dict] | None = None


def _require_participant(db: Session, dm_id: str, user_id: str) -> models.DM:
    dm = db.query(models.DM).filter(models.DM.id == dm_id).first()
    if not dm:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="DM not found")
    participant = db.query(models.DMParticipant).filter(
        models.DMParticipant.dm_id == dm_id,
        models.DMParticipant.user_id == user_id,
    ).first()
    if not participant:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not a participant of this DM")
    return dm

@router.get("")
def list_dms(user: models.User = Depends(get_current_user), db: Session = Depends(get_db)):
    rows = db.query(models.DMParticipant.dm_id).filter(
        models.DMParticipant.user_id == user.id
    ).all()
    dm_ids = [r[0] for r in rows]
    dms = db.query(models.DM).filter(models.DM.id.in_(dm_ids)).all() if dm_ids else []
    return {"dms": [serializers.dm_to_dict(d, db) for d in dms]}


@router.post("")
def create_dm(
    body: CreateDMRequest,
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    other_id = body.user_id
    if not other_id or other_id == user.id:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid user")

    other = db.query(models.User).filter(models.User.id == other_id).first()
    if not other:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")

    # Existing 1:1 DM?
    my_dm_ids = [r[0] for r in db.query(models.DMParticipant.dm_id).filter(
        models.DMParticipant.user_id == user.id
    ).all()]
    for dm_id in my_dm_ids:
        parts = [p.user_id for p in db.query(models.DMParticipant).filter(
            models.DMParticipant.dm_id == dm_id
        ).all()]
        if len(parts) == 2 and other_id in parts:
            dm = db.query(models.DM).filter(models.DM.id == dm_id).first()
            return serializers.dm_to_dict(dm, db)

    dm = models.DM()
    db.add(dm)
    db.flush()
    db.add(models.DMParticipant(dm_id=dm.id, user_id=user.id))
    db.add(models.DMParticipant(dm_id=dm.id, user_id=other_id))
    db.commit()
    db.refresh(dm)
    return serializers.dm_to_dict(dm, db)


@router.get("/{dm_id}/messages")
def get_dm_messages(
    dm_id: str,
    limit: int = 100,
    before: str = "",
    anchor: str = "",
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    _require_participant(db, dm_id, user.id)
    chat_key = sudo_mod.chat_key_dm(dm_id)
    sudo_mod.require_chat_access(user, db, chat_key)
    limit = max(1, min(limit, 200))
    q = db.query(models.Message).filter(models.Message.dm_id == dm_id)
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
    reads = [
        {
            "user_id": r.user_id,
            "last_message_id": r.last_message_id or "",
            "read_at": serializers.to_iso(r.read_at),
        }
        for r in db.query(models.DMRead).filter(models.DMRead.dm_id == dm_id).all()
    ]
    role_map = serializers.role_badges_for_users(db, [m.author_id for m in msgs])
    return {
        "messages": [
            serializers.message_to_dict(m, db, user.id, viewer_name=user.username,
                                        role_map=role_map)
            for m in msgs
        ],
        "reads": reads,
    }


@router.post("/{dm_id}/messages")
async def send_dm_message(
    dm_id: str,
    body: SendDMMessageRequest,
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    _require_participant(db, dm_id, user.id)
    try:
        msg = e2ee.store_encrypted_dm_message(db, user, dm_id, body.model_dump())
    except e2ee.E2EEError as exc:
        raise HTTPException(status_code=exc.http_status, detail=exc.message)

    participants = [r[0] for r in db.query(models.DMParticipant.user_id).filter(
        models.DMParticipant.dm_id == dm_id
    ).all()]
    live = serializers.message_to_dict(msg, db, user.id, for_ws=True)
    await manager.send_to_users(participants, ws_payload(500, live))
    try:
        from ..ws_handlers import _notify_message
        # No plaintext, ciphertext or sender-chosen text is placed in push
        # notifications for encrypted DMs.
        await _notify_message(
            db, user, "New encrypted message", msg.id, participants, [],
            dm_id=dm_id, where="a direct message",
        )
    except Exception:
        pass
    return serializers.message_to_dict(msg, db, user.id, viewer_name=user.username)


class ReadDMRequest(BaseModel):
    message_id: str = ""


@router.post("/{dm_id}/read")
async def mark_dm_read(
    dm_id: str,
    body: ReadDMRequest,
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Mark this DM as read; the other participant(s) get a 'Seen' event."""
    _require_participant(db, dm_id, user.id)
    msg_id = (body.message_id or "").strip()
    if not msg_id:
        latest = db.query(models.Message).filter(
            models.Message.dm_id == dm_id
        ).order_by(models.Message.created_at.desc()).first()
        msg_id = latest.id if latest else ""
    row = db.query(models.DMRead).filter(
        models.DMRead.dm_id == dm_id,
        models.DMRead.user_id == user.id,
    ).first()
    previous_read_at = row.read_at if row else None
    if row:
        if msg_id:
            row.last_message_id = msg_id
        row.read_at = models.utcnow()
    else:
        row = models.DMRead(dm_id=dm_id, user_id=user.id, last_message_id=msg_id)
        db.add(row)
    db.commit()
    db.refresh(row)
    read_at_iso = serializers.to_iso(row.read_at)
    others = [r[0] for r in db.query(models.DMParticipant.user_id).filter(
        models.DMParticipant.dm_id == dm_id,
        models.DMParticipant.user_id != user.id,
    ).all()]
    await manager.send_to_users(others, ws_payload(DM_READ, {
        "dm_id": dm_id,
        "user_id": user.id,
        "username": user.username,
        "message_id": row.last_message_id or "",
        "read_at": read_at_iso,
        "previous_read_at": serializers.to_iso(previous_read_at),
    }))
    return {"success": True, "read_at": read_at_iso}


@router.post("/{dm_id}/clear")
def clear_dm_chat(
    dm_id: str,
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Hide this DM's whole history for me (needs the 2FA window open)."""
    _require_participant(db, dm_id, user.id)
    sudo_mod.require_sudo(user)
    chat_key = sudo_mod.chat_key_dm(dm_id)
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


@router.delete("/{dm_id}")
def delete_dm(
    dm_id: str,
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    _require_participant(db, dm_id, user.id)
    db.query(models.DMParticipant).filter(
        models.DMParticipant.dm_id == dm_id,
        models.DMParticipant.user_id == user.id,
    ).delete()
    db.commit()
    return {"success": True}
