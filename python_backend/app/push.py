"""Web Push delivery for ChatApp.

The browser subscription is stored per device.  VAPID keys are generated once
and kept in ``app_settings`` so they survive restarts; the public key is handed
to the browser when it subscribes.

Push is best-effort: a failed endpoint is removed after the push service says
it is gone, and every other failure is counted but never breaks chat.
"""
from __future__ import annotations

import asyncio
import base64
import json
import logging
import os
import threading
from datetime import datetime, timezone

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from pywebpush import WebPushException, webpush
from sqlalchemy.orm import Session

from . import models
from . import notification_prefs as notif_prefs
from .database import SessionLocal

logger = logging.getLogger("chatapp.push")

VAPID_PRIVATE_KEY = "push_vapid_private"
VAPID_PUBLIC_KEY = "push_vapid_public"
VAPID_SUB = os.environ.get(
    "CHATAPP_VAPID_SUB",
    "mailto:admin@sscchat.dpdns.org",
)
_VAPID_LOCK = threading.Lock()
_VAPID_CACHE: tuple[str, str] | None = None


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _generate_vapid() -> tuple[str, str]:
    key = ec.generate_private_key(ec.SECP256R1())
    # py_vapid's from_string() expects a base64url DER (or raw) key, not PEM.
    # Store DER so every later push can sign without another conversion.
    private_der = key.private_bytes(
        encoding=serialization.Encoding.DER,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    )
    public_raw = key.public_key().public_bytes(
        encoding=serialization.Encoding.X962,
        format=serialization.PublicFormat.UncompressedPoint,
    )
    return _b64url(private_der), _b64url(public_raw)


def _normalize_private_key(value: str) -> str:
    """Convert an older PEM VAPID key to the base64url DER format py_vapid wants."""
    text = (value or "").strip()
    if not text or "-----BEGIN" not in text:
        return text
    key = serialization.load_pem_private_key(text.encode("ascii"), password=None)
    private_der = key.private_bytes(
        encoding=serialization.Encoding.DER,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    )
    return _b64url(private_der)


def _setting(db: Session, key: str) -> str:
    row = db.query(models.AppSetting).filter(models.AppSetting.key == key).first()
    return (row.value or "") if row else ""


def _save_setting(db: Session, key: str, value: str):
    row = db.query(models.AppSetting).filter(models.AppSetting.key == key).first()
    if row:
        row.value = value
        row.updated_at = models.utcnow()
    else:
        db.add(models.AppSetting(key=key, value=value))


def get_vapid_keys(db: Session) -> tuple[str, str]:
    """Return (private key, public base64url), generating them on first use."""
    global _VAPID_CACHE
    if _VAPID_CACHE:
        return _VAPID_CACHE
    with _VAPID_LOCK:
        if _VAPID_CACHE:
            return _VAPID_CACHE
        private_key = _setting(db, VAPID_PRIVATE_KEY)
        public_b64 = _setting(db, VAPID_PUBLIC_KEY)
        if not private_key:
            private_key, public_b64 = _generate_vapid()
            _save_setting(db, VAPID_PRIVATE_KEY, private_key)
            _save_setting(db, VAPID_PUBLIC_KEY, public_b64)
            db.commit()
        else:
            normalized = _normalize_private_key(private_key)
            if normalized != private_key:
                private_key = normalized
                _save_setting(db, VAPID_PRIVATE_KEY, private_key)
                db.commit()
            if not public_b64:
                key = serialization.load_der_private_key(
                    base64.urlsafe_b64decode(private_key + "=" * (-len(private_key) % 4)),
                    password=None,
                )
                public_b64 = _b64url(key.public_key().public_bytes(
                    encoding=serialization.Encoding.X962,
                    format=serialization.PublicFormat.UncompressedPoint,
                ))
                _save_setting(db, VAPID_PUBLIC_KEY, public_b64)
                db.commit()
        _VAPID_CACHE = (private_key, public_b64)
        return _VAPID_CACHE


def _unread_badge_total(db: Session, user_id: str, cap: int = 100) -> int:
    """Count unread channel/thread/DM messages, capped for app-badge use.

    This mirrors the badge total the web client calculates so a push opened
    from a cold start shows the same number on the app icon.  The cap lets us
    stop querying once the only remaining information is "more than 99".
    """
    total = 0
    my_servers = [
        row[0]
        for row in db.query(models.ServerMember.server_id).filter(
            models.ServerMember.user_id == user_id
        ).all()
    ]
    if my_servers:
        reads = {
            row.channel_id: row.read_at
            for row in db.query(models.ChannelRead).filter(
                models.ChannelRead.user_id == user_id,
                models.ChannelRead.channel_id.in_(
                    db.query(models.Channel.id).filter(
                        models.Channel.server_id.in_(my_servers)
                    )
                ),
            ).all()
        }
        for channel_id, read_at in reads.items():
            if not read_at:
                continue
            total += db.query(models.Message).filter(
                models.Message.channel_id == channel_id,
                models.Message.created_at > read_at,
                models.Message.author_id != user_id,
            ).count()
            if total >= cap:
                return cap

    dm_ids = [
        row[0]
        for row in db.query(models.DMParticipant.dm_id).filter(
            models.DMParticipant.user_id == user_id
        ).all()
    ]
    if dm_ids:
        dm_reads = {
            row.dm_id: row.read_at
            for row in db.query(models.DMRead).filter(
                models.DMRead.user_id == user_id,
                models.DMRead.dm_id.in_(dm_ids),
            ).all()
        }
        for dm_id, read_at in dm_reads.items():
            if not read_at:
                continue
            total += db.query(models.Message).filter(
                models.Message.dm_id == dm_id,
                models.Message.created_at > read_at,
                models.Message.author_id != user_id,
            ).count()
            if total >= cap:
                return cap
    return min(total, cap)


def _notification_url(data: dict | None) -> str:
    data = data or {}
    if data.get("thread_id") and data.get("thread_parent_id"):
        return (
            "/web/?open=thread&id=" + str(data.get("thread_id"))
            + "&parent=" + str(data.get("thread_parent_id"))
        )
    if data.get("channel_id"):
        return (
            "/web/?open=channel&id=" + str(data.get("channel_id"))
            + "&server=" + str(data.get("server_id") or "")
        )
    if data.get("dm_id"):
        return "/web/?open=dm&id=" + str(data.get("dm_id"))
    return "/web/"


def _send_one(subscription: models.PushSubscription, payload: dict,
              private_key: str) -> tuple[str, int | None]:
    info = {
        "endpoint": subscription.endpoint,
        "keys": {
            "p256dh": subscription.p256dh or "",
            "auth": subscription.auth or "",
        },
    }
    try:
        webpush(
            subscription_info=info,
            data=json.dumps(payload, separators=(",", ":")),
            vapid_private_key=private_key,
            vapid_claims={"sub": VAPID_SUB},
            ttl=86400,
            timeout=15,
        )
        return "ok", None
    except WebPushException as exc:
        code = getattr(getattr(exc, "response", None), "status_code", None)
        # 401/403 usually means the subscription was created with a different
        # VAPID key (or the endpoint has expired).  Removing it makes the next
        # page load create a clean subscription instead of failing forever.
        if code in (401, 403, 404, 410):
            logger.warning("Web push rejected a subscription (HTTP %s)", code)
            return "gone", code
        detail = ""
        try:
            detail = (exc.response.text or "")[:300] if exc.response is not None else ""
        except Exception:
            pass
        logger.warning("Web push failed (HTTP %s): %s", code, detail or str(exc)[:300])
        return "error", code
    except Exception as exc:
        logger.warning("Web push failed: %s", str(exc)[:300])
        return "error", None


async def send_push_to_user(
    user_id: str,
    title: str,
    body: str = "",
    data: dict | None = None,
    *,
    force: bool = False,
) -> int:
    """Send one push notification to every subscribed device for a user.

    Returns the number of successful deliveries.  This is safe to call from a
    background task: it opens and closes its own database session.
    """
    db = SessionLocal()
    try:
        user = db.query(models.User).filter(models.User.id == user_id).first()
        if not user or user.deactivated:
            return 0
        prefs = notif_prefs.parse_prefs(user)
        if not prefs.get("push", True) and not force:
            return 0
        if not force and notif_prefs.quiet_now(prefs):
            return 0
        subs = db.query(models.PushSubscription).filter(
            models.PushSubscription.user_id == user_id
        ).all()
        if not subs:
            return 0
        private_key, _ = get_vapid_keys(db)
        payload = {
            "title": (title or "ChatApp")[:120],
            "body": (body or "")[:240],
            "data": data or {},
            "url": _notification_url(data),
            # The service worker uses this while the page is not running.
            # A value above 99 asks the Badging API for a dot without a count.
            "badge": _unread_badge_total(db, user_id),
        }
        delivered = 0
        for sub in list(subs):
            result, code = await asyncio.to_thread(_send_one, sub, payload, private_key)
            if result == "ok":
                delivered += 1
                sub.failed_count = 0
                sub.last_used_at = datetime.now(timezone.utc).replace(tzinfo=None)
            elif result == "gone":
                db.delete(sub)
            else:
                sub.failed_count = int(sub.failed_count or 0) + 1
                # Drop endpoints that have failed persistently.
                if sub.failed_count >= 8:
                    db.delete(sub)
        db.commit()
        return delivered
    except Exception:
        db.rollback()
        return 0
    finally:
        db.close()
