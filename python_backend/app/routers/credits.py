"""Public credits page and the owner-only editor behind it.

The credits document is stored as one JSON value in ``app_settings``.  Keeping
it as a single document makes add/remove/reorder atomic from the client's
point of view and avoids a schema migration for every future layout tweak.

Only configured superadmins (by default ``net_fix``) may change it.  Everyone
else can read the page, including signed-out visitors.
"""
from __future__ import annotations

import json

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from .. import models
from ..database import get_db
from ..deps import get_current_user
from ..permissions import is_superadmin
from ..ws_manager import manager, ws_payload

router = APIRouter(tags=["credits"])

SETTING_KEY = "credits"
MAX_MEMBERS = 50
MAX_TITLE = 80
MAX_SUBTITLE = 160
MAX_NAME = 64
MAX_ROLE = 80

DEFAULT_CREDITS = {
    "title": "ChatApp Credits",
    "subtitle": "The people behind the app.",
    "members": [
        {"name": "NET_FIX", "role": "Owner / CEO"},
        {"name": "E_E", "role": "Developer / GUI Developer"},
    ],
}


class CreditMember(BaseModel):
    name: str = ""
    role: str = ""


class CreditsUpdate(BaseModel):
    title: str = ""
    subtitle: str = ""
    members: list[CreditMember] = Field(default_factory=list)


def _clean(value: str | None, limit: int, fallback: str = "") -> str:
    """Trim control characters/newlines and cap the length."""
    text = "".join(ch for ch in str(value or "") if ch >= " " and ch != "\x7f")
    text = " ".join(text.split())
    return (text[:limit].strip() or fallback)


def _normalize(raw: object) -> dict:
    data = raw if isinstance(raw, dict) else {}
    members: list[dict[str, str]] = []
    seen: set[str] = set()
    raw_members = data.get("members")
    if not isinstance(raw_members, list):
        raw_members = []
    for item in raw_members[:MAX_MEMBERS]:
        if not isinstance(item, dict):
            continue
        name = _clean(item.get("name"), MAX_NAME)
        if not name:
            continue
        key = name.casefold()
        if key in seen:
            continue
        seen.add(key)
        members.append({
            "name": name,
            "role": _clean(item.get("role"), MAX_ROLE, "Contributor"),
        })
    return {
        "title": _clean(data.get("title"), MAX_TITLE, DEFAULT_CREDITS["title"]),
        "subtitle": _clean(data.get("subtitle"), MAX_SUBTITLE, DEFAULT_CREDITS["subtitle"]),
        "members": members,
    }


def _default_document() -> dict:
    return _normalize(DEFAULT_CREDITS)


def _get_or_create(db: Session) -> tuple[dict, models.AppSetting]:
    row = db.query(models.AppSetting).filter(models.AppSetting.key == SETTING_KEY).first()
    if row is None:
        document = _default_document()
        row = models.AppSetting(
            key=SETTING_KEY,
            value=json.dumps(document, ensure_ascii=False),
            updated_at=models.utcnow(),
        )
        db.add(row)
        try:
            db.commit()
        except Exception:
            # A simultaneous first read may have created it. Re-read instead
            # of failing the page.
            db.rollback()
            row = db.query(models.AppSetting).filter(
                models.AppSetting.key == SETTING_KEY).first()
            if row is None:
                raise
        else:
            db.refresh(row)
            return document, row

    try:
        document = _normalize(json.loads(row.value or "{}"))
    except (TypeError, ValueError):
        document = _default_document()
    return document, row


def require_credit_editor(user: models.User = Depends(get_current_user)) -> models.User:
    if not is_superadmin(user):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only the owner account can edit credits",
        )
    return user


@router.get("/credits")
def get_credits(db: Session = Depends(get_db)) -> dict:
    """The public credits document shown in the web client."""
    document, _ = _get_or_create(db)
    return document


@router.put("/credits")
async def update_credits(
    body: CreditsUpdate,
    user: models.User = Depends(require_credit_editor),
    db: Session = Depends(get_db),
) -> dict:
    """Replace the credits document. Superadmins only."""
    payload = body.model_dump() if hasattr(body, "model_dump") else body.dict()
    raw_members = payload.get("members") or []
    if len(raw_members) > MAX_MEMBERS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Credits can contain at most {MAX_MEMBERS} profiles",
        )

    seen_names: set[str] = set()
    for item in raw_members:
        name = _clean(item.get("name") if isinstance(item, dict) else "", MAX_NAME)
        if not name:
            continue
        key = name.casefold()
        if key in seen_names:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Duplicate credit name: {name}",
            )
        seen_names.add(key)

    document = _normalize(payload)
    if not document["members"] and raw_members:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Every credit profile needs a name",
        )

    row = db.query(models.AppSetting).filter(models.AppSetting.key == SETTING_KEY).first()
    if row is None:
        row = models.AppSetting(key=SETTING_KEY)
    row.value = json.dumps(document, ensure_ascii=False)
    row.updated_at = models.utcnow()
    db.add(row)
    db.add(models.AdminAction(
        admin_id=user.id,
        admin_username=user.username,
        action="update_credits",
        target="credits",
        detail=f"{len(document['members'])} profile(s)",
    ))
    db.commit()

    # Open clients update immediately; the C++ client ignores unknown types.
    try:
        await manager.broadcast(ws_payload(822, document))
    except Exception:
        pass
    return document
