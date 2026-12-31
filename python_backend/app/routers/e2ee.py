"""REST endpoints for the end-to-end encryption key directory."""
from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from .. import auth_abuse as abuse, e2ee, models
from ..database import get_db
from ..deps import get_current_user, get_current_session_id
from ..ws_manager import manager

router = APIRouter(prefix="/e2ee", tags=["e2ee"])


class DeviceRegisterRequest(BaseModel):
    device_id: str = Field(default="", max_length=64)
    identity_key: str = Field(default="", max_length=256)
    signing_key: str = Field(default="", max_length=256)
    device_signature: str = Field(default="", max_length=512)
    device_name: str = Field(default="", max_length=128)
    one_time_keys: list[dict] = Field(default_factory=list)
    fallback_key: dict | None = None


@router.get("/config")
def get_config():
    """Public capability description (no secrets)."""
    return e2ee.e2ee_config()


@router.get("/devices")
def my_devices(
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    directory = e2ee.directory_response(db, user.id)
    return {
        "devices": directory["devices"],
        "revision": directory["revision"],
        "revoked_device_ids": directory["revoked_device_ids"],
        "directory_key": directory["directory_key"],
        "directory_signature": directory["directory_signature"],
        "config": e2ee.e2ee_config(),
    }


@router.post("/devices")
def register_device(
    body: DeviceRegisterRequest,
    request: Request,
    user: models.User = Depends(get_current_user),
    session_id: str = Depends(get_current_session_id),
    db: Session = Depends(get_db),
):
    ip = abuse.client_ip(request)
    abuse.enforce_begin(db, abuse.new_device_rules(user.id, ip))
    try:
        device = e2ee.register_device(
            db, user, body.model_dump(), auth_session_id=session_id
        )
    except e2ee.E2EEError as exc:
        raise HTTPException(status_code=exc.http_status, detail=exc.message)
    directory = e2ee.directory_response(db, user.id)
    return {
        "success": True,
        "device": device,
        "devices": directory["devices"],
        "revision": directory["revision"],
        "revoked_device_ids": directory["revoked_device_ids"],
        "directory_key": directory["directory_key"],
        "directory_signature": directory["directory_signature"],
    }


@router.delete("/devices/{device_id}")
async def delete_device(
    device_id: str,
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    try:
        result = e2ee.revoke_device(db, user, device_id)
    except e2ee.E2EEError as exc:
        raise HTTPException(status_code=exc.http_status, detail=exc.message)
    for sid in result.pop("revoked_session_ids", []):
        await manager.close_session(user.id, sid, 4401, "Device revoked")
    return result


@router.get("/users/{user_id}/devices")
def user_devices(
    user_id: str,
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Signed public identity directory lookup (no prekeys are claimed)."""
    target = db.query(models.User).filter(models.User.id == user_id).first()
    if not target or target.deactivated or target.is_bot:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND,
                            detail="Recipient not found")
    return e2ee.directory_response(db, target.id)


@router.get("/users/{user_id}/bundle")
def user_bundle(
    user_id: str,
    device_id: str = Query(default="", max_length=64),
    target_device_id: str = Query(default="", max_length=64),
    claim: bool = Query(default=True),
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Fetch device keys and claim prekeys only for requested new sessions."""
    target = db.query(models.User).filter(models.User.id == user_id).first()
    if not target or target.deactivated or target.is_bot:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND,
                            detail="Recipient not found")
    try:
        return e2ee.claim_bundle(
            db, target,
            claimer_device_id=device_id,
            target_device_id=target_device_id,
            claim=claim,
            claimer_user_id=user.id,
        )
    except e2ee.E2EEError as exc:
        raise HTTPException(status_code=exc.http_status, detail=exc.message)
