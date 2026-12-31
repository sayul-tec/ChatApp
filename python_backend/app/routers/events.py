"""Read-only live-event state for clients (any signed-in user)."""
from fastapi import APIRouter, Depends

from .. import events, models
from ..deps import get_current_user

router = APIRouter(prefix="/events", tags=["events"])


@router.get("")
def current_events(user: models.User = Depends(get_current_user)):
    return events.get_state()
