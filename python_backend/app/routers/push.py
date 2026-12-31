"""Browser push subscription endpoints."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ..database import get_db
from ..deps import get_current_user
from .. import models
from ..push import get_vapid_keys, send_push_to_user

router = APIRouter(prefix="/push", tags=["push"])


class PushKeys(BaseModel):
    p256dh: str = ""
    auth: str = ""


class PushSubscriptionRequest(BaseModel):
    endpoint: str
    keys: PushKeys | None = None
    user_agent: str = ""


class UnsubscribeRequest(BaseModel):
    endpoint: str


@router.get("/vapid-public-key")
def vapid_public_key(db: Session = Depends(get_db)):
    _, public_b64 = get_vapid_keys(db)
    return {"public_key": public_b64}


@router.get("/status")
def push_status(
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    rows = db.query(models.PushSubscription).filter(
        models.PushSubscription.user_id == user.id
    ).all()
    return {
        "subscriptions": len(rows),
        "devices": [
            {
                "id": row.id,
                "user_agent": row.user_agent or "",
                "created_at": row.created_at.isoformat() if row.created_at else "",
                "last_used_at": row.last_used_at.isoformat() if row.last_used_at else "",
            }
            for row in rows
        ],
    }


@router.post("/subscribe")
def subscribe(
    body: PushSubscriptionRequest,
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    endpoint = (body.endpoint or "").strip()
    if not endpoint.startswith("https://") or len(endpoint) > 1000:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                            detail="Invalid push endpoint")
    keys = body.keys or PushKeys()
    p256dh = (keys.p256dh or "").strip()
    auth = (keys.auth or "").strip()
    if not p256dh or not auth:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                            detail="Push keys are missing")
    if len(p256dh) > 500 or len(auth) > 500:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                            detail="Push keys are too long")

    row = db.query(models.PushSubscription).filter(
        models.PushSubscription.endpoint == endpoint
    ).first()
    if row:
        # A shared browser may switch accounts; the newest account owns it.
        row.user_id = user.id
        row.p256dh = p256dh
        row.auth = auth
        row.user_agent = (body.user_agent or "")[:255]
        row.failed_count = 0
    else:
        db.add(models.PushSubscription(
            user_id=user.id,
            endpoint=endpoint,
            p256dh=p256dh,
            auth=auth,
            user_agent=(body.user_agent or "")[:255],
        ))
    db.commit()
    count = db.query(models.PushSubscription).filter(
        models.PushSubscription.user_id == user.id
    ).count()
    return {"success": True, "subscriptions": count}


@router.delete("/subscribe")
def unsubscribe(
    body: UnsubscribeRequest,
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    endpoint = (body.endpoint or "").strip()
    db.query(models.PushSubscription).filter(
        models.PushSubscription.user_id == user.id,
        models.PushSubscription.endpoint == endpoint,
    ).delete(synchronize_session=False)
    db.commit()
    count = db.query(models.PushSubscription).filter(
        models.PushSubscription.user_id == user.id
    ).count()
    return {"success": True, "subscriptions": count}


@router.post("/test")
async def test_push(
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    count = db.query(models.PushSubscription).filter(
        models.PushSubscription.user_id == user.id
    ).count()
    if not count:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                            detail="This browser is not subscribed to push notifications")
    delivered = await send_push_to_user(
        user.id,
        "ChatApp push test",
        "Background notifications are working.",
        {"kind": "test"},
        force=True,
    )
    return {"success": True, "delivered": delivered, "subscriptions": count}
