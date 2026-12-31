"""REST endpoints for per-user server folders."""
from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.orm import Session

from .. import models
from .. import server_folders as folder_store
from ..database import get_db
from ..deps import get_current_user

router = APIRouter(prefix="/users/me/server-folders", tags=["server-folders"])


class ServerFolderGroupRequest(BaseModel):
    server_id: str
    target_server_id: str


class ServerFolderUpdateRequest(BaseModel):
    name: str | None = None
    color: str | None = None
    collapsed: bool | None = None


@router.get("")
def get_server_folders(
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """Return the current user's server folders."""
    return folder_store.get_folders(db, user.id)


@router.post("/group")
def group_server_folders(
    body: ServerFolderGroupRequest,
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """Create a folder or move a server by dropping it onto another server."""
    return folder_store.group_servers(db, user.id, body.server_id, body.target_server_id)


@router.patch("/{folder_id}")
def update_server_folder(
    folder_id: str,
    body: ServerFolderUpdateRequest,
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """Rename, collapse, or recolour (ChatApp+ only) a folder."""
    return folder_store.update_folder(
        db,
        user.id,
        folder_id,
        name=body.name,
        color=body.color,
        collapsed=body.collapsed,
    )


@router.delete("/{folder_id}")
def delete_server_folder(
    folder_id: str,
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """Remove a folder and leave its servers ungrouped."""
    return folder_store.delete_folder(db, user.id, folder_id)
