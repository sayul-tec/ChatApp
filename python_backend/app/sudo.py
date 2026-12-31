"""Sensitive-action confirmation: a 20-minute "already verified" window.

After the user proves identity with 2FA (or with the account password when no
2FA is set up), the window stays open for SUDO_WINDOW_MINUTES. A chain of
sensitive actions — open a locked chat, clear a chat, deactivate the account —
then only asks once.
"""
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException

from . import models

SUDO_WINDOW_MINUTES = 20


def _aware(dt: datetime | None) -> datetime | None:
    """SQLite returns naive datetimes; they are stored in UTC."""
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


def has_sudo(user: models.User) -> bool:
    """True when the 2FA window is still open for this user."""
    until = _aware(user.sudo_until)
    return until is not None and datetime.now(timezone.utc) < until


def open_window(user: models.User) -> None:
    user.sudo_until = models.utcnow() + timedelta(minutes=SUDO_WINDOW_MINUTES)


def require_sudo(user: models.User) -> None:
    """Raise 428 when the user must confirm with 2FA before this action."""
    if not has_sudo(user):
        raise HTTPException(status_code=428, detail="2FA required")


def sudo_until_iso(user: models.User) -> str:
    """ISO timestamp for the end of the window ('' when none)."""
    from .serializers import to_iso
    return to_iso(user.sudo_until) if user.sudo_until else ""


def chat_key_channel(channel_id: str) -> str:
    return f"ch:{channel_id}"


def chat_key_dm(dm_id: str) -> str:
    return f"dm:{dm_id}"


def is_locked(db, user_id: str, chat_key: str) -> bool:
    return db.query(models.ChatLock).filter(
        models.ChatLock.user_id == user_id,
        models.ChatLock.chat_key == chat_key,
    ).first() is not None


def require_chat_access(user: models.User, db, chat_key: str) -> None:
    """Locked chats need the 2FA window open (428 otherwise)."""
    if is_locked(db, user.id, chat_key) and not has_sudo(user):
        raise HTTPException(status_code=428, detail="2FA required")


def cleared_at_for(db, user_id: str, chat_key: str):
    row = db.query(models.ChatClear).filter(
        models.ChatClear.user_id == user_id,
        models.ChatClear.chat_key == chat_key,
    ).first()
    return row.cleared_at if row else None
