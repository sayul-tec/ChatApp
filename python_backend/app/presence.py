"""Presence tracking with a short disconnect grace period.

The database stores the status a user *chose* (online, idle, dnd, invisible).
Whether they are actually connected is tracked here, in memory. When the last
socket closes the user is kept "present" for a few seconds so that page
reloads, network blips and app restarts do not flash them offline for everyone.
Only after the grace window expires is an offline presence broadcast sent.

"invisible" is the stored form of a manual "offline" choice: the user stays
connected but other users see them as offline.
"""
import asyncio
import time
from collections.abc import Awaitable, Callable

from .ws_manager import manager

GRACE_SECONDS = 15.0

CHOSEN_STATUSES = ("online", "idle", "dnd", "invisible")

_grace_until: dict[str, float] = {}
_offline_tasks: dict[str, asyncio.Task] = {}


def is_present(user_id: str) -> bool:
    """True while the user has a socket or is inside the disconnect grace window."""
    if manager.is_online(user_id):
        return True
    deadline = _grace_until.get(user_id)
    return deadline is not None and time.monotonic() < deadline


def effective_status(user) -> str:
    """The status other users should see for this user."""
    if not is_present(user.id):
        return "offline"
    status = (user.status or "").strip().lower()
    if status in ("", "offline"):
        return "online"
    if status == "invisible":
        return "offline"
    return status if status in ("online", "idle", "dnd") else "online"


def normalize_status(value) -> str:
    """Map a status chosen in a client to the value stored in the database.

    "offline" is a manual choice to appear offline; it is stored as "invisible"
    so that it survives reconnects. Unknown values fall back to online.
    """
    v = str(value or "").strip().lower()
    if v in ("offline", "invisible"):
        return "invisible"
    return v if v in ("online", "idle", "dnd") else "online"


def normalize_stored_status(value) -> str:
    """Repair a stored status when the user connects (legacy rows may hold "offline")."""
    v = (value or "").strip().lower()
    return v if v in CHOSEN_STATUSES else "online"


def on_connect(user_id: str) -> None:
    """Cancel any pending offline announcement for this user."""
    _grace_until.pop(user_id, None)
    task = _offline_tasks.pop(user_id, None)
    if task and not task.done():
        task.cancel()


def on_disconnect(user_id: str, announce_offline: Callable[[], Awaitable[None]]) -> None:
    """Start (or restart) the grace timer for a user with no sockets left.

    ``announce_offline`` is awaited once the grace window expires without the
    user reconnecting; it should broadcast the offline presence event.
    """
    if manager.is_online(user_id):
        # Another tab/device is still connected: nothing changed.
        on_connect(user_id)
        return

    _grace_until[user_id] = time.monotonic() + GRACE_SECONDS
    old = _offline_tasks.pop(user_id, None)
    if old and not old.done():
        old.cancel()

    async def _expire():
        try:
            await asyncio.sleep(GRACE_SECONDS)
            if manager.is_online(user_id):
                _grace_until.pop(user_id, None)
                return
            _grace_until.pop(user_id, None)
            if _offline_tasks.get(user_id) is asyncio.current_task():
                _offline_tasks.pop(user_id, None)
            await announce_offline()
        except asyncio.CancelledError:
            raise
        except Exception:
            pass

    _offline_tasks[user_id] = asyncio.create_task(_expire())
