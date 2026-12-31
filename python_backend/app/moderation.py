"""Shared moderation helpers.

The server, admin panel, and bot engine all need the same small set of rules
for mutes and protected members. Keeping them here avoids three slightly
different implementations of the same permission checks.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from . import models
from .permissions import is_superadmin
from .ws_manager import manager, ws_payload

SERVER_MEMBER_UPDATE = 309
SERVER_MEMBER_REMOVE = 308

MAX_MUTE_MINUTES = 7 * 24 * 60  # one week


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def as_utc(value: datetime | None) -> datetime | None:
    """SQLite returns naive datetimes; treat every stored time as UTC."""
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def active_mute_until(member: models.ServerMember | None,
                      now: datetime | None = None) -> datetime | None:
    """Return the end of an active mute, or None when the member is not muted."""
    if member is None:
        return None
    until = as_utc(getattr(member, "muted_until", None))
    if until is None:
        return None
    current = now or now_utc()
    return until if until > current else None


def is_muted(member: models.ServerMember | None) -> bool:
    return active_mute_until(member) is not None


def mute_until_iso(member: models.ServerMember | None) -> str:
    until = active_mute_until(member)
    return until.isoformat() if until else ""


def set_member_mute(member: models.ServerMember, minutes: int, reason: str = "",
                    by: str = "") -> datetime:
    minutes = max(1, min(int(minutes or 1), MAX_MUTE_MINUTES))
    until = now_utc() + timedelta(minutes=minutes)
    member.muted_until = until
    member.mute_reason = (reason or "").strip()[:255]
    member.muted_by = (by or "").strip()[:64]
    return until


def clear_member_mute(member: models.ServerMember) -> None:
    member.muted_until = None
    member.mute_reason = ""
    member.muted_by = ""


def member_role(db: Session, server_id: str, user_id: str) -> str:
    member = db.query(models.ServerMember).filter(
        models.ServerMember.server_id == server_id,
        models.ServerMember.user_id == user_id,
    ).first()
    return member.role if member else ""


def is_protected_member(db: Session, server: models.Server, user_id: str) -> bool:
    """True for the owner, global superadmins, and server moderators.

    Bots may only moderate ordinary members. This keeps a compromised or
    over-eager bot script from kicking the people who can repair the server.
    """
    if not user_id:
        return True
    if server and user_id == server.owner_id:
        return True
    target = db.query(models.User).filter(models.User.id == user_id).first()
    if target is not None and is_superadmin(target):
        return True
    return member_role(db, server.id, user_id) == "admin"


def resolve_user_reference(db: Session, reference: Any) -> models.User | None:
    ref = str(reference or "").strip().lstrip("@")
    if not ref:
        return None
    return db.query(models.User).filter(or_(
        models.User.id == ref,
        func.lower(models.User.username) == ref.lower(),
    )).first()


def resolve_member_reference(db: Session, server_id: str,
                             reference: Any) -> tuple[models.User | None,
                                                      models.ServerMember | None]:
    """Resolve a bot action target by user id or username."""
    ref = str(reference or "").strip().lstrip("@")
    if not ref:
        return None, None
    row = db.query(models.ServerMember, models.User).join(
        models.User, models.User.id == models.ServerMember.user_id
    ).filter(
        models.ServerMember.server_id == server_id,
        or_(
            models.User.id == ref,
            func.lower(models.User.username) == ref.lower(),
        ),
    ).first()
    if not row:
        return None, None
    return row[1], row[0]


def member_ids(db: Session, server_id: str) -> list[str]:
    return [row[0] for row in db.query(models.ServerMember.user_id).filter(
        models.ServerMember.server_id == server_id
    ).all()]


def mute_payload(server_id: str, user_id: str,
                 member: models.ServerMember | None) -> dict[str, Any]:
    until = active_mute_until(member)
    return {
        "server_id": server_id,
        "user_id": user_id,
        "muted": bool(until),
        "muted_until": until.isoformat() if until else "",
        "mute_reason": (getattr(member, "mute_reason", "") or "") if until else "",
        "muted_by": (getattr(member, "muted_by", "") or "") if until else "",
    }


async def announce_member_update(server_id: str, user_id: str,
                                 member: models.ServerMember | None,
                                 db: Session | None = None) -> None:
    ids = member_ids(db, server_id) if db is not None else []
    if not ids:
        return
    await manager.send_to_users(
        ids, ws_payload(SERVER_MEMBER_UPDATE, mute_payload(server_id, user_id, member))
    )


async def announce_member_removed(server_id: str, user_id: str,
                                  db: Session | None = None, reason: str = "",
                                  server_name: str = "") -> None:
    ids = member_ids(db, server_id) if db is not None else []
    payload: dict[str, Any] = {
        "server_id": server_id,
        "user_id": user_id,
    }
    if reason:
        payload["reason"] = reason
    if server_name:
        payload["server_name"] = server_name
    await manager.send_to_users(
        list(dict.fromkeys(ids + [user_id])),
        ws_payload(SERVER_MEMBER_REMOVE, payload),
    )
