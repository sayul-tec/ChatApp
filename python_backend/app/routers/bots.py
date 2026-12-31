"""Owner-only bot management for a server."""
from __future__ import annotations

import re

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy.orm import Session

from .. import bot_engine, models, serializers
from ..bot_safety import validate_source
from ..database import get_db
from ..deps import get_current_user
from ..permissions import is_superadmin

router = APIRouter(prefix="/servers/{server_id}/bots", tags=["bots"])

MAX_SOURCE = 20_000
MAX_NAME = 64
MAX_DESCRIPTION = 255
_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")


class BotCreateRequest(BaseModel):
    name: str
    description: str = ""
    source: str = ""
    enabled: bool = True
    color: str = "#00e0ff"
    default_channel_id: str = ""


class BotUpdateRequest(BaseModel):
    name: str | None = None
    description: str | None = None
    source: str | None = None
    enabled: bool | None = None
    color: str | None = None
    default_channel_id: str | None = None


class BotValidateRequest(BaseModel):
    source: str = ""


class BotTestRequest(BaseModel):
    source: str = ""
    bot_id: str = ""
    message: str = "hello"
    channel_id: str = ""


def _server_or_404(db: Session, server_id: str) -> models.Server:
    server = db.query(models.Server).filter(models.Server.id == server_id).first()
    if not server:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Server not found")
    return server


def _require_owner(server: models.Server, user: models.User) -> None:
    if server.owner_id != user.id and not is_superadmin(user):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only the server owner can manage bots",
        )


def _bot_or_404(db: Session, server_id: str, bot_id: str) -> models.Bot:
    bot = db.query(models.Bot).filter(
        models.Bot.id == bot_id,
        models.Bot.server_id == server_id,
        models.Bot.deleted == False,  # noqa: E712
    ).first()
    if not bot:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Bot not found")
    return bot


def _clean_name(db: Session, server_id: str, value: str, exclude_id: str = "") -> str:
    name = (value or "").strip()
    if len(name) < 2:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Bot name must be at least 2 characters")
    if len(name) > MAX_NAME:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Bot name must be {MAX_NAME} characters or fewer")
    query = db.query(models.Bot).filter(
        models.Bot.server_id == server_id,
        models.Bot.deleted == False,  # noqa: E712
        models.Bot.name == name,
    )
    if exclude_id:
        query = query.filter(models.Bot.id != exclude_id)
    if query.first():
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="A bot with that name already exists")
    return name


def _clean_color(value: str) -> str:
    color = (value or "").strip()
    return color if _COLOR_RE.match(color) else "#00e0ff"


def _clean_channel(db: Session, server_id: str, channel_id: str) -> str:
    value = (channel_id or "").strip()
    if not value:
        return ""
    channel = db.query(models.Channel).filter(
        models.Channel.id == value,
        models.Channel.server_id == server_id,
        models.Channel.type.in_((0, 4)),
    ).first()
    if not channel:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Default channel must be a text channel in this server")
    return value


def _clean_source(source: str) -> str:
    value = source or ""
    if len(value) > MAX_SOURCE:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Bot source must be {MAX_SOURCE} characters or fewer")
    error = validate_source(value)
    if error:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=error)
    return value


@router.get("")
def list_bots(
    server_id: str,
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    server = _server_or_404(db, server_id)
    _require_owner(server, user)
    bots = db.query(models.Bot).filter(
        models.Bot.server_id == server_id,
        models.Bot.deleted == False,  # noqa: E712
    ).order_by(models.Bot.created_at.asc()).all()
    return {"bots": [serializers.bot_to_dict(bot, db, include_source=True) for bot in bots]}


@router.post("")
def create_bot(
    server_id: str,
    body: BotCreateRequest,
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    server = _server_or_404(db, server_id)
    _require_owner(server, user)
    bot = models.Bot(
        server_id=server_id,
        name=_clean_name(db, server_id, body.name),
        description=(body.description or "").strip()[:MAX_DESCRIPTION],
        source=_clean_source(body.source),
        enabled=bool(body.enabled),
        color=_clean_color(body.color),
        default_channel_id=_clean_channel(db, server_id, body.default_channel_id),
        created_by=user.id,
    )
    db.add(bot)
    db.commit()
    db.refresh(bot)
    return serializers.bot_to_dict(bot, db, include_source=True)


@router.post("/validate")
def validate_bot(
    server_id: str,
    body: BotValidateRequest,
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    server = _server_or_404(db, server_id)
    _require_owner(server, user)
    error = validate_source(body.source or "")
    return {"ok": not bool(error), "error": error}


@router.post("/test")
async def test_bot(
    server_id: str,
    body: BotTestRequest,
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Dry-run the current editor source against a fake message.

    No messages are posted and no moderation action is applied. The response
    lists the actions the bot *would* take.
    """
    server = _server_or_404(db, server_id)
    _require_owner(server, user)
    stored = None
    if body.bot_id:
        stored = _bot_or_404(db, server_id, body.bot_id)
    source = body.source if body.source.strip() else (stored.source if stored else "")
    if not source.strip():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Add some bot source before testing",
        )
    name = stored.name if stored else "Test bot"
    default_channel = stored.default_channel_id if stored else ""
    return await bot_engine.run_bot_test(
        db, server, user, source,
        message=body.message,
        channel_id=body.channel_id,
        bot_name=name,
        default_channel_id=default_channel,
    )


@router.get("/{bot_id}/logs")
def bot_logs(
    server_id: str,
    bot_id: str,
    limit: int = 50,
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    server = _server_or_404(db, server_id)
    _require_owner(server, user)
    bot = _bot_or_404(db, server_id, bot_id)
    limit = max(1, min(int(limit), 200))
    rows = db.query(models.BotRunLog).filter(
        models.BotRunLog.bot_id == bot.id
    ).order_by(models.BotRunLog.created_at.desc()).limit(limit).all()
    channel_ids = {row.channel_id for row in rows if row.channel_id}
    names = {c.id: c.name for c in db.query(models.Channel).filter(
        models.Channel.id.in_(channel_ids)).all()} if channel_ids else {}
    out = []
    for row in rows:
        data = serializers.bot_run_to_dict(row)
        data["channel_name"] = names.get(row.channel_id, "")
        out.append(data)
    return {"logs": out}


@router.delete("/{bot_id}/logs")
def clear_bot_logs(
    server_id: str,
    bot_id: str,
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    server = _server_or_404(db, server_id)
    _require_owner(server, user)
    bot = _bot_or_404(db, server_id, bot_id)
    deleted = db.query(models.BotRunLog).filter(
        models.BotRunLog.bot_id == bot.id
    ).delete(synchronize_session=False)
    db.commit()
    return {"success": True, "deleted": deleted}


@router.patch("/{bot_id}")
def update_bot(
    server_id: str,
    bot_id: str,
    body: BotUpdateRequest,
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    server = _server_or_404(db, server_id)
    _require_owner(server, user)
    bot = _bot_or_404(db, server_id, bot_id)
    changed = body.model_fields_set
    if "name" in changed and body.name is not None:
        bot.name = _clean_name(db, server_id, body.name, exclude_id=bot.id)
    if "description" in changed and body.description is not None:
        bot.description = body.description.strip()[:MAX_DESCRIPTION]
    if "source" in changed and body.source is not None:
        bot.source = _clean_source(body.source)
        bot.last_error = ""
    if "enabled" in changed and body.enabled is not None:
        bot.enabled = bool(body.enabled)
    if "color" in changed and body.color is not None:
        bot.color = _clean_color(body.color)
    if "default_channel_id" in changed and body.default_channel_id is not None:
        bot.default_channel_id = _clean_channel(db, server_id, body.default_channel_id)
    bot.updated_at = models.utcnow()
    db.commit()
    db.refresh(bot)
    return serializers.bot_to_dict(bot, db, include_source=True)


@router.delete("/{bot_id}")
def delete_bot(
    server_id: str,
    bot_id: str,
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    server = _server_or_404(db, server_id)
    _require_owner(server, user)
    bot = _bot_or_404(db, server_id, bot_id)
    # Soft-delete so old bot messages keep their name/avatar in history.
    bot.deleted = True
    bot.enabled = False
    bot.updated_at = models.utcnow()
    db.commit()
    return {"success": True}
