"""Per-user server folders for the server rail.

Folders are stored as one JSON document per user in the existing
``app_settings`` table (``server_folders_<user_id>``), so no schema migration
is required.  A folder is created when one joined server is dragged onto
another joined server.  Server membership is always re-checked against the
database before stored folder state is trusted or changed.

ChatApp+ members can colour their folders and can create more folders than
free accounts.  Colours are cosmetic preferences and are ignored by the web
client unless ChatApp+ is active.
"""
from __future__ import annotations

import json
import re
import secrets
import threading
from datetime import datetime, timezone
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from . import models
from . import shop as shop_store

SETTING_PREFIX = "server_folders_"
MAX_SERVERS_PER_FOLDER = 100
MAX_NAME_LENGTH = 40
HEX_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")

_STORE_LOCK = threading.RLock()


def setting_key(user_id: str) -> str:
    return f"{SETTING_PREFIX}{user_id}"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: datetime | None) -> str:
    if dt is None:
        return ""
    return dt.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _fresh_state() -> dict[str, Any]:
    return {"folders": []}


def _load_json(row: models.AppSetting | None) -> Any:
    if row is None:
        return None
    try:
        return json.loads(row.value or "{}")
    except (TypeError, ValueError):
        return None


def _member_server_ids(db: Session, user_id: str) -> set[str]:
    rows = db.query(models.ServerMember.server_id).filter(
        models.ServerMember.user_id == user_id
    ).all()
    return {str(row[0]) for row in rows if row and row[0]}


def _clean_name(value: object, fallback: str = "") -> str:
    cleaned = " ".join(str(value or "").split())[:MAX_NAME_LENGTH]
    return cleaned or fallback


def _clean_color(value: object) -> str:
    color = str(value or "").strip()
    if not color:
        return ""
    if not HEX_COLOR_RE.match(color):
        return ""
    return color.lower()


def _normalize_state(raw: object, member_ids: set[str] | None = None) -> dict[str, Any]:
    source = raw if isinstance(raw, dict) else {}
    raw_folders = source.get("folders")
    folders: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    seen_servers: set[str] = set()
    if not isinstance(raw_folders, list):
        return _fresh_state()
    for entry in raw_folders:
        if not isinstance(entry, dict):
            continue
        folder_id = str(entry.get("id") or "")[:48]
        if not folder_id or folder_id in seen_ids:
            continue
        servers: list[str] = []
        raw_servers = entry.get("servers")
        if isinstance(raw_servers, list):
            for server_id in raw_servers:
                sid = str(server_id or "")[:48]
                if not sid or sid in seen_servers:
                    continue
                if member_ids is not None and sid not in member_ids:
                    continue
                servers.append(sid)
                seen_servers.add(sid)
        if len(servers) < 2:
            # A folder needs at least two joined servers.  The remaining
            # server simply appears ungrouped in the rail.
            continue
        folders.append({
            "id": folder_id,
            "name": _clean_name(entry.get("name"), "Folder"),
            "color": _clean_color(entry.get("color")),
            "collapsed": bool(entry.get("collapsed")),
            "servers": servers,
        })
        seen_ids.add(folder_id)
        if len(folders) >= shop_store.PLUS_FOLDER_LIMIT:
            break
    return {"folders": folders}


def _write_state(row: models.AppSetting, state: dict[str, Any]) -> None:
    row.value = json.dumps(state, ensure_ascii=False)
    row.updated_at = models.utcnow()


def _load_state(
    db: Session,
    user_id: str,
    member_ids: set[str],
    *,
    create: bool = False,
) -> tuple[dict[str, Any], models.AppSetting | None]:
    key = setting_key(user_id)
    row = db.query(models.AppSetting).filter(models.AppSetting.key == key).first()
    if row is None:
        if not create:
            return _fresh_state(), None
        state = _fresh_state()
        row = models.AppSetting(
            key=key,
            value=json.dumps(state, ensure_ascii=False),
            updated_at=models.utcnow(),
        )
        db.add(row)
        try:
            db.commit()
        except Exception:
            db.rollback()
            row = db.query(models.AppSetting).filter(models.AppSetting.key == key).first()
            if row is None:
                raise
        else:
            db.refresh(row)
            return state, row
    raw = _load_json(row)
    state = _normalize_state(raw, member_ids)
    if state != raw:
        _write_state(row, state)
        try:
            db.commit()
        except Exception:
            db.rollback()
            raise
    return state, row


def _save_state(db: Session, row: models.AppSetting, state: dict[str, Any]) -> None:
    _write_state(row, state)
    try:
        db.commit()
    except Exception:
        db.rollback()
        raise


def _can_color(db: Session, user_id: str) -> bool:
    try:
        return bool(shop_store.public_cosmetics(db, user_id).get("plus"))
    except Exception:
        return False


def _folder_limit(can_color: bool) -> int:
    return shop_store.PLUS_FOLDER_LIMIT if can_color else shop_store.FREE_FOLDER_LIMIT


def _payload(state: dict[str, Any], can_color: bool) -> dict[str, Any]:
    folders = [
        {
            "id": folder["id"],
            "name": folder["name"],
            "color": folder["color"],
            "collapsed": bool(folder["collapsed"]),
            "servers": list(folder["servers"]),
            "server_count": len(folder["servers"]),
        }
        for folder in state.get("folders") or []
    ]
    return {
        "folders": folders,
        "can_color": bool(can_color),
        "folder_limit": _folder_limit(can_color),
        "free_folder_limit": shop_store.FREE_FOLDER_LIMIT,
        "plus_folder_limit": shop_store.PLUS_FOLDER_LIMIT,
        "max_servers_per_folder": MAX_SERVERS_PER_FOLDER,
    }


def get_folders(db: Session, user_id: str) -> dict[str, Any]:
    member_ids = _member_server_ids(db, user_id)
    with _STORE_LOCK:
        state, _row = _load_state(db, user_id, member_ids)
    return _payload(state, _can_color(db, user_id))


def _folder_index(folders: list[dict[str, Any]], server_id: str) -> int:
    for idx, folder in enumerate(folders):
        if server_id in folder["servers"]:
            return idx
    return -1


def _next_folder_name(folders: list[dict[str, Any]]) -> str:
    existing = {folder["name"].casefold() for folder in folders}
    n = 1
    while f"Folder {n}".casefold() in existing:
        n += 1
    return f"Folder {n}"


def _new_folder_id(folders: list[dict[str, Any]]) -> str:
    existing = {folder["id"] for folder in folders}
    for _ in range(20):
        candidate = "sf_" + secrets.token_hex(6)
        if candidate not in existing:
            return candidate
    return "sf_" + secrets.token_hex(12)


def group_servers(db: Session, user_id: str, server_id: str, target_server_id: str) -> dict[str, Any]:
    """Create a folder or move ``server_id`` next to ``target_server_id``.

    Both servers must be joined by the current user.  Dropping an ungrouped
    server onto another ungrouped server creates a new folder containing both.
    Dropping onto a server that is already in a folder adds/moves the dragged
    server into that folder.  A folder with fewer than two servers is dissolved.
    """
    source = str(server_id or "").strip()[:48]
    target = str(target_server_id or "").strip()[:48]
    if not source or not target:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Choose two servers")
    if source == target:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Drop a server onto a different server to create a folder",
        )
    member_ids = _member_server_ids(db, user_id)
    if source not in member_ids or target not in member_ids:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Server not found")

    with _STORE_LOCK:
        state, row = _load_state(db, user_id, member_ids, create=True)
        if row is None:
            raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Folder state unavailable")
        can_color = _can_color(db, user_id)
        folders = state["folders"]
        src_idx = _folder_index(folders, source)
        tgt_idx = _folder_index(folders, target)
        if src_idx >= 0 and src_idx == tgt_idx:
            return {**_payload(state, can_color), "message": "Those servers are already in the same folder."}

        if tgt_idx >= 0:
            # Move into the folder containing the drop target.
            if src_idx >= 0:
                source_folder = folders[src_idx]
                source_folder["servers"].remove(source)
                if len(source_folder["servers"]) < 2:
                    folders.pop(src_idx)
                    if src_idx < tgt_idx:
                        tgt_idx -= 1
            target_folder = folders[tgt_idx]
            if source not in target_folder["servers"]:
                if len(target_folder["servers"]) >= MAX_SERVERS_PER_FOLDER:
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail=f"A folder can hold up to {MAX_SERVERS_PER_FOLDER} servers",
                    )
                target_folder["servers"].append(source)
            message = f"Added server to {target_folder['name']}."
        elif src_idx >= 0:
            # Target is ungrouped: move it into the dragged server's folder.
            source_folder = folders[src_idx]
            if len(source_folder["servers"]) >= MAX_SERVERS_PER_FOLDER:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"A folder can hold up to {MAX_SERVERS_PER_FOLDER} servers",
                )
            source_folder["servers"].append(target)
            message = f"Added server to {source_folder['name']}."
        else:
            if len(folders) >= _folder_limit(can_color):
                if can_color:
                    detail = f"You can create up to {shop_store.PLUS_FOLDER_LIMIT} server folders."
                else:
                    detail = (
                        f"Free accounts can create up to {shop_store.FREE_FOLDER_LIMIT} server folders. "
                        f"ChatApp+ raises the limit to {shop_store.PLUS_FOLDER_LIMIT}."
                    )
                raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=detail)
            name = _next_folder_name(folders)
            folders.append({
                "id": _new_folder_id(folders),
                "name": name,
                "color": "",
                "collapsed": False,
                "servers": [target, source],
            })
            message = f"Created {name}."

        # Normalize again so a folder can never store duplicate server ids.
        state = _normalize_state(state, member_ids)
        _save_state(db, row, state)
        return {**_payload(state, can_color), "message": message}


def _find_folder(state: dict[str, Any], folder_id: str) -> dict[str, Any]:
    wanted = str(folder_id or "").strip()
    for folder in state["folders"]:
        if folder["id"] == wanted:
            return folder
    raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Server folder not found")


def update_folder(
    db: Session,
    user_id: str,
    folder_id: str,
    *,
    name: str | None = None,
    color: str | None = None,
    collapsed: bool | None = None,
) -> dict[str, Any]:
    member_ids = _member_server_ids(db, user_id)
    with _STORE_LOCK:
        state, row = _load_state(db, user_id, member_ids, create=True)
        if row is None:
            raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Folder state unavailable")
        folder = _find_folder(state, folder_id)
        can_color = _can_color(db, user_id)
        if name is not None:
            cleaned_name = _clean_name(name)
            if not cleaned_name:
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Folder name cannot be empty")
            folder["name"] = cleaned_name
        if color is not None:
            raw_color = str(color or "").strip()
            if raw_color:
                if not can_color:
                    raise HTTPException(
                        status_code=status.HTTP_403_FORBIDDEN,
                        detail="ChatApp+ is required to change folder colours",
                    )
                if not HEX_COLOR_RE.match(raw_color):
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail="Folder colour must be a hex colour like #5b8cff",
                    )
                folder["color"] = raw_color.lower()
            else:
                folder["color"] = ""
        if collapsed is not None:
            folder["collapsed"] = bool(collapsed)
        state = _normalize_state(state, member_ids)
        _save_state(db, row, state)
        return {**_payload(state, can_color), "message": "Folder updated."}


def delete_folder(db: Session, user_id: str, folder_id: str) -> dict[str, Any]:
    member_ids = _member_server_ids(db, user_id)
    with _STORE_LOCK:
        state, row = _load_state(db, user_id, member_ids, create=True)
        if row is None:
            raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Folder state unavailable")
        folder = _find_folder(state, folder_id)
        state["folders"] = [f for f in state["folders"] if f["id"] != folder["id"]]
        _save_state(db, row, state)
        return {
            **_payload(state, _can_color(db, user_id)),
            "message": f"Removed {folder['name']}. Servers are ungrouped.",
        }
