"""Developer test account endpoints (Dev Lab).

These endpoints are only available to ``dev_testing`` (configurable with
``CHATAPP_DEV_TESTING_USERNAME``). They power the experimental Dev Lab tab in
the web client and are intentionally kept separate from the normal admin API:

* ``GET  /dev/status``        - server/client diagnostics
* ``POST /dev/events/reset``  - clear songs + rickroll and notify every client
* ``POST /dev/notify``        - send a test notification to the developer only

The normal chat/admin API does not depend on this router, so removing the
developer account from ``CHATAPP_SUPERADMINS`` still leaves the Dev Lab
endpoints gated by ``is_developer``.
"""
import os
import platform
import time
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from .. import events as live_events
from .. import models
from ..database import get_db
from ..deps import get_current_user
from ..permissions import is_developer, is_superadmin
from ..ws_handlers import notify_user
from ..ws_manager import manager, ws_payload

router = APIRouter(prefix="/dev", tags=["developer"])

STARTED_AT = time.time()


def _iso(timestamp: float) -> str:
    dt = datetime.fromtimestamp(timestamp, tz=timezone.utc)
    return dt.strftime("%Y-%m-%dT%H:%M:%S.") + f"{dt.microsecond // 1000:03d}Z"


def require_developer(user: models.User = Depends(get_current_user)) -> models.User:
    if not is_developer(user):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Developer account only",
        )
    return user


def _audit(db: Session, user: models.User, action: str, detail: str = "") -> None:
    db.add(models.AdminAction(
        admin_id=user.id,
        admin_username=user.username,
        action=action[:64],
        target="dev_testing",
        detail=(detail or "")[:512],
    ))
    db.commit()


class DevNotifyRequest(BaseModel):
    title: str = Field(default="Developer test", min_length=1, max_length=120)
    body: str = Field(default="Dev Lab notification", max_length=500)


@router.get("/status")
def dev_status(user: models.User = Depends(require_developer),
               db: Session = Depends(get_db)):
    online_ids = sorted(manager.online_user_ids())
    counts = {
        "users": db.query(models.User).count(),
        "active_users": db.query(models.User).filter(
            models.User.deactivated == False).count(),  # noqa: E712
        "servers": db.query(models.Server).count(),
        "channels": db.query(models.Channel).count(),
        "messages": db.query(models.Message).count(),
        "dms": db.query(models.DM).count(),
        "notifications": db.query(models.Notification).count(),
        "remembered_devices": db.query(models.TrustedDevice).count(),
        "admin_actions": db.query(models.AdminAction).count(),
    }
    return {
        "ok": True,
        "server": {
            "name": "ChatApp",
            "version": "1.0.0",
            "python": platform.python_version(),
            "platform": platform.platform(),
            "pid": os.getpid(),
            "started_at": _iso(STARTED_AT),
            "uptime_seconds": int(time.time() - STARTED_AT),
            "server_time": _iso(time.time()),
        },
        "user": {
            "id": user.id,
            "username": user.username,
            "developer": True,
            "superadmin": is_superadmin(user),
        },
        "counts": counts,
        "online": {
            "count": len(online_ids),
            "user_ids": online_ids,
        },
        "websocket": {
            "connections": manager.connection_count(),
            "users": len(online_ids),
        },
        "events": live_events.get_state(),
        "experimental_features": {
            "ws_inspector": "Live WebSocket frame inspector overlay",
            "debug_hud": "Compact connection/event diagnostics HUD",
            "compact_messages": "Denser message list for large channels",
            "neon_glow": "Extra cyan glow on active controls",
            "low_latency": "Disable non-essential CSS animations",
        },
    }


@router.post("/events/reset")
async def dev_reset_events(user: models.User = Depends(require_developer),
                           db: Session = Depends(get_db)):
    state = live_events.reset_state()
    await manager.broadcast(ws_payload(
        live_events.EVENT_STATE, {"songs": state["songs"]}))
    await manager.broadcast(ws_payload(
        live_events.EVENT_RICKROLL, {"action": "stop"}))
    _audit(db, user, "dev_events_reset")
    return {"success": True, "events": state}


@router.post("/notify")
async def dev_notify(body: DevNotifyRequest,
                     user: models.User = Depends(require_developer),
                     db: Session = Depends(get_db)):
    title = body.title.strip()
    if not title:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                            detail="Title is required")
    note = await notify_user(
        db, user.id, "developer", title, body.body.strip())
    _audit(db, user, "dev_notify", detail=title[:200])
    return {"success": True, "notification_id": note.id}
