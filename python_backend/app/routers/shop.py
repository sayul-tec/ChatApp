"""REST endpoints for the ChatApp cosmetic shop and ChatApp+."""
from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.orm import Session

from .. import models
from .. import shop as shop_store
from ..database import get_db
from ..deps import get_current_user

router = APIRouter(prefix="/shop", tags=["shop"])


class ShopItemRequest(BaseModel):
    item_id: str


class ShopEquipRequest(BaseModel):
    slot: str
    item_id: str = ""


class ShopGiftRequest(BaseModel):
    item_id: str
    recipient_id: str
    message: str = ""


@router.get("")
def get_shop(
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """Return the catalogue, wallet, inventory and current ChatApp+ status."""
    return shop_store.get_shop_payload(db, user.id)


@router.post("/purchase")
def purchase_shop_item(
    body: ShopItemRequest,
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """Buy an item using in-app coins; the server computes ChatApp+ pricing."""
    return shop_store.purchase_item(db, user.id, body.item_id)


@router.post("/plus")
def activate_chat_plus(
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """Activate or extend ChatApp+ membership with in-app coins."""
    return shop_store.activate_plus(db, user.id)


@router.post("/gift")
async def gift_shop_item(
    body: ShopGiftRequest,
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """Send a paid item or ChatApp+ to another member using in-app coins."""
    return await shop_store.gift_item(db, user, body.item_id, body.recipient_id, body.message)


@router.post("/daily")
def claim_shop_daily(
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """Claim the once-per-day coin reward (doubled while ChatApp+ is active)."""
    return shop_store.claim_daily(db, user.id)


@router.post("/equip")
def equip_shop_item(
    body: ShopEquipRequest,
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """Equip or remove an owned cosmetic item."""
    return shop_store.equip_item(db, user.id, body.slot, body.item_id)
