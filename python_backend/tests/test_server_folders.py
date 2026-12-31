"""Regression tests for per-user server folders and new ChatApp+ perks.

SAFETY: these tests use a throwaway temporary SQLite database and fresh
synthetic accounts only.  The live chat.db, live uploads and real secrets are
never touched.
"""
from __future__ import annotations

import os
import sys
import tempfile
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

BASE = Path(__file__).resolve().parent.parent
ROOT = BASE.parent
sys.path.insert(0, str(BASE))
sys.path.insert(0, str(ROOT))

FOLDERS_TEST_DIR = Path(tempfile.mkdtemp(prefix="chatapp-folder-tests-"))
os.environ.setdefault("CHATAPP_DATABASE_URL", f"sqlite:///{(FOLDERS_TEST_DIR / 'folders.db').as_posix()}")
os.environ.setdefault("CHATAPP_SECRET", "folders-test-secret-never-use-in-production")
os.environ.setdefault("CHATAPP_SHOW_2FA_CODES", "1")

from fastapi.testclient import TestClient  # noqa: E402

from app import shop as shop_store  # noqa: E402
from app.main import app  # noqa: E402

API = "/api/v1"


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


def register(client: TestClient, prefix: str = "folder") -> dict:
    name = f"{prefix}_{uuid.uuid4().hex[:10]}"
    password = "Folder-Test-Pass-123!"
    res = client.post(f"{API}/auth/register", json={
        "username": name,
        "email": f"{name}@example.com",
        "password": password,
    })
    assert res.status_code == 200, res.text
    data = res.json()
    return {
        "id": data["user"]["id"],
        "username": name,
        "password": password,
        "headers": {"Authorization": "Bearer " + data["access_token"]},
    }


def create_server(client: TestClient, user: dict, name: str) -> dict:
    res = client.post(f"{API}/servers", headers=user["headers"], json={"name": name})
    assert res.status_code == 200, res.text
    return res.json()


def folders_state(client: TestClient, user: dict) -> dict:
    res = client.get(f"{API}/users/me/server-folders", headers=user["headers"])
    assert res.status_code == 200, res.text
    return res.json()


def group(client: TestClient, user: dict, source_id: str, target_id: str):
    return client.post(
        f"{API}/users/me/server-folders/group",
        headers=user["headers"],
        json={"server_id": source_id, "target_server_id": target_id},
    )


def patch_folder(client: TestClient, user: dict, folder_id: str, body: dict):
    return client.patch(
        f"{API}/users/me/server-folders/{folder_id}",
        headers=user["headers"],
        json=body,
    )


def test_server_folders_start_empty_and_require_auth(client):
    assert client.get(f"{API}/users/me/server-folders").status_code in (401, 403)
    user = register(client, "folderempty")
    state = folders_state(client, user)
    assert state["folders"] == []
    assert state["can_color"] is False
    assert state["folder_limit"] == 5
    assert state["free_folder_limit"] == 5
    assert state["plus_folder_limit"] == 25


def test_drag_server_onto_server_creates_folder_and_manages_groups(client):
    user = register(client, "drag")
    outsider = register(client, "dragoutsider")
    a = create_server(client, user, "Alpha")
    b = create_server(client, user, "Beta")
    c = create_server(client, user, "Gamma")
    e = create_server(client, user, "Epsilon")
    f = create_server(client, user, "Zeta")
    other = create_server(client, outsider, "Not Joined")

    # Only servers the user has joined may be grouped.
    assert group(client, user, a["id"], other["id"]).status_code == 404
    assert group(client, user, a["id"], a["id"]).status_code == 400
    assert group(client, user, "missing-server", b["id"]).status_code == 404
    assert folders_state(client, user)["folders"] == []

    # Dragging an ungrouped server onto another creates a folder with both.
    created = group(client, user, a["id"], b["id"])
    assert created.status_code == 200, created.text
    created_data = created.json()
    assert created_data["message"] == "Created Folder 1."
    assert len(created_data["folders"]) == 1
    folder = created_data["folders"][0]
    assert folder["name"] == "Folder 1"
    assert folder["servers"] == [b["id"], a["id"]]
    assert folder["server_count"] == 2
    assert folder["color"] == ""
    assert folder["collapsed"] is False

    # Dropping another server onto a server already in a folder adds it.
    added = group(client, user, c["id"], b["id"])
    assert added.status_code == 200, added.text
    folder = added.json()["folders"][0]
    assert folder["servers"] == [b["id"], a["id"], c["id"]]
    assert len(added.json()["folders"]) == 1

    # Dropping inside the same folder is a friendly no-op.
    again = group(client, user, a["id"], b["id"])
    assert again.status_code == 200, again.text
    assert "already" in again.json()["message"].lower()
    assert again.json()["folders"][0]["servers"] == [b["id"], a["id"], c["id"]]

    # A second folder is created by dragging E onto F.
    second = group(client, user, e["id"], f["id"])
    assert second.status_code == 200, second.text
    assert second.json()["folders"][1]["name"] == "Folder 2"

    # Moving a server between folders removes it from the old one.
    moved = group(client, user, c["id"], f["id"])
    assert moved.status_code == 200, moved.text
    moved_folders = {folder["name"]: folder for folder in moved.json()["folders"]}
    assert moved_folders["Folder 1"]["servers"] == [b["id"], a["id"]]
    assert moved_folders["Folder 2"]["servers"] == [f["id"], e["id"], c["id"]]

    # Moving one of the last two servers out dissolves the now-single folder.
    folded = group(client, user, a["id"], f["id"])
    assert folded.status_code == 200, folded.text
    remaining = folded.json()["folders"]
    assert len(remaining) == 1
    assert remaining[0]["name"] == "Folder 2"
    assert remaining[0]["servers"] == [f["id"], e["id"], c["id"], a["id"]]
    # Beta is now ungrouped and still joined.
    joined_ids = {s["id"] for s in client.get(f"{API}/servers", headers=user["headers"]).json()["servers"]}
    assert b["id"] in joined_ids and a["id"] in joined_ids

    folder_id = remaining[0]["id"]
    # Rename + collapse are available to free accounts.
    updated = patch_folder(client, user, folder_id, {"name": "  Favourites   & Friends ", "collapsed": True})
    assert updated.status_code == 200, updated.text
    saved = updated.json()["folders"][0]
    assert saved["name"] == "Favourites & Friends"
    assert saved["collapsed"] is True

    # Folder colours are a ChatApp+ perk.
    colored = patch_folder(client, user, folder_id, {"color": "#ff5fa2"})
    assert colored.status_code == 403
    assert "ChatApp+" in colored.json()["detail"]
    assert folders_state(client, user)["folders"][0]["color"] == ""

    assert patch_folder(client, user, folder_id, {"name": "   "}).status_code == 400
    assert patch_folder(client, user, "missing-folder", {"name": "Nope"}).status_code == 404

    # Deleting a folder keeps the servers joined and simply makes them ungrouped.
    deleted = client.delete(
        f"{API}/users/me/server-folders/{folder_id}", headers=user["headers"]
    )
    assert deleted.status_code == 200, deleted.text
    assert "ungrouped" in deleted.json()["message"].lower()
    assert deleted.json()["folders"] == []
    joined_ids = {s["id"] for s in client.get(f"{API}/servers", headers=user["headers"]).json()["servers"]}
    assert {a["id"], b["id"], c["id"], e["id"], f["id"]} <= joined_ids

    # Membership is re-checked when a server is left: stale folder entries disappear.
    regroup = group(client, user, b["id"], c["id"])
    assert regroup.status_code == 200, regroup.text
    assert len(regroup.json()["folders"]) == 1
    left = client.post(f"{API}/servers/{c['id']}/leave", headers=user["headers"])
    assert left.status_code == 200, left.text
    after_leave = folders_state(client, user)
    assert after_leave["folders"] == []


def test_plus_folder_colors_and_folder_limit(client, monkeypatch):
    user = register(client, "foldercolor")
    servers = [create_server(client, user, f"Folder Limit {i}") for i in range(12)]

    # Free accounts can create 5 folders.
    for i in range(5):
        res = group(client, user, servers[i * 2 + 1]["id"], servers[i * 2]["id"])
        assert res.status_code == 200, res.text
    assert len(folders_state(client, user)["folders"]) == 5
    blocked = group(client, user, servers[11]["id"], servers[10]["id"])
    assert blocked.status_code == 403
    assert "ChatApp+" in blocked.json()["detail"]
    assert "25" in blocked.json()["detail"]
    assert len(folders_state(client, user)["folders"]) == 5

    # ChatApp+ raises the limit and unlocks preset + custom colours.
    plus = client.post(f"{API}/shop/plus", headers=user["headers"], json={})
    assert plus.status_code == 200, plus.text
    plus_payload = plus.json()
    assert plus_payload["plus"]["active"] is True
    benefits = " ".join(plus_payload["plus"]["benefits"]).lower()
    assert "colored server folders" in benefits
    assert "25 folders" in benefits and "5" in benefits

    allowed = group(client, user, servers[11]["id"], servers[10]["id"])
    assert allowed.status_code == 200, allowed.text
    state = allowed.json()
    assert len(state["folders"]) == 6
    assert state["can_color"] is True
    assert state["folder_limit"] == 25
    folder_id = state["folders"][0]["id"]

    preset = patch_folder(client, user, folder_id, {"color": "#FF5FA2"})
    assert preset.status_code == 200, preset.text
    assert preset.json()["folders"][0]["color"] == "#ff5fa2"

    custom = patch_folder(client, user, folder_id, {"color": "#12AB34"})
    assert custom.status_code == 200, custom.text
    assert custom.json()["folders"][0]["color"] == "#12ab34"

    invalid = patch_folder(client, user, folder_id, {"color": "rainbow"})
    assert invalid.status_code == 400
    assert "hex" in invalid.json()["detail"].lower()

    cleared = patch_folder(client, user, folder_id, {"color": ""})
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["folders"][0]["color"] == ""
    restored = patch_folder(client, user, folder_id, {"color": "#00d5ff"})
    assert restored.status_code == 200, restored.text
    assert restored.json()["folders"][0]["color"] == "#00d5ff"

    # Once Plus expires the saved colour remains stored for renewal, but it can
    # no longer be changed or applied and the free folder limit is reported.
    future = datetime.now(timezone.utc) + timedelta(days=31)
    monkeypatch.setattr(shop_store, "_now", lambda: future)
    expired = folders_state(client, user)
    assert expired["can_color"] is False
    assert expired["folder_limit"] == 5
    assert len(expired["folders"]) == 6  # existing folders are not destroyed
    saved_folder = next(f for f in expired["folders"] if f["id"] == folder_id)
    assert saved_folder["color"] == "#00d5ff"
    locked = patch_folder(client, user, folder_id, {"color": "#ff4d5e"})
    assert locked.status_code == 403
    assert "ChatApp+" in locked.json()["detail"]
    # Renaming still works after expiry.
    renamed = patch_folder(client, user, folder_id, {"name": "Saved"})
    assert renamed.status_code == 200, renamed.text
    assert renamed.json()["folders"][0]["name"] == "Saved"


def test_member_list_includes_plus_cosmetics_for_chat_identity(client):
    owner = register(client, "memberowner")
    member = register(client, "memberplus")
    server = create_server(client, owner, "Styled Members")
    joined = client.post(
        f"{API}/servers/join",
        headers=member["headers"],
        json={"invite_code": server["invite_code"]},
    )
    assert joined.status_code == 200, joined.text

    plus = client.post(f"{API}/shop/plus", headers=member["headers"], json={})
    assert plus.status_code == 200, plus.text
    for slot, item_id in (("animated_pic", "apic-plus"), ("accessory", "acc-plus")):
        res = client.post(
            f"{API}/shop/equip",
            headers=member["headers"],
            json={"slot": slot, "item_id": item_id},
        )
        assert res.status_code == 200, res.text

    members = client.get(
        f"{API}/servers/{server['id']}/members", headers=owner["headers"]
    ).json()["members"]
    by_id = {m["id"]: m for m in members}
    assert by_id[member["id"]]["shop_cosmetics"] == {
        "plus": True, "frame": "apic-plus", "accessory": "acc-plus",
    }
    assert by_id[owner["id"]]["shop_cosmetics"] == {
        "plus": False, "frame": "", "accessory": "",
    }
    # The profile route still exposes the same public cosmetics.
    profile = client.get(f"{API}/users/{member['id']}", headers=owner["headers"]).json()
    assert profile["shop_cosmetics"] == by_id[member["id"]]["shop_cosmetics"]


def test_server_folder_frontend_hooks_exist():
    web = BASE / "web"
    index = (web / "index.html").read_text(encoding="utf-8")
    app_js = (web / "app.js").read_text(encoding="utf-8")
    style_css = (web / "style.css").read_text(encoding="utf-8")

    assert 'id="folderModal"' in index
    assert 'id="folderModalBody"' in index
    assert 'id="folderModalClose"' in index

    for hook in (
        "function loadServerFolders",
        "function applyServerFolders",
        "function renderRail",
        "function railServerButton",
        "function railFolderEl",
        "function groupServers",
        "function toggleServerFolder",
        "function openFolderModal",
        "function renderFolderModal",
        "function saveServerFolder",
        "function dissolveServerFolder",
        "function folderDisplayColor",
        "function hasChatAppPlus",
        "/users/me/server-folders/group",
        "data-folder-swatch",
        "folderModal",
        "draggable = true",
        'dataTransfer.setData("application/x-chatapp-server"',
        "rail-drop-target",
        "rail-folder-drop",
        "function shopEmojiLookup",
        "function ownsShopEmoji",
        "shopStickerHtml(id, true)",
        "member-name",
        "profile-plus",
    ):
        assert hook in app_js, hook

    for selector in (
        ".rail-folder",
        ".rail-folder.has-color",
        ".rail-folder-glyph",
        ".rail-folder.rail-folder-drop",
        ".rail-btn.rail-drop-target",
        ".folder-card",
        ".folder-swatch",
        ".folder-swatch.active",
        ".folder-color-locked",
        ".member-name",
        ".member .shop-plus-name",
        ".profile-card.profile-plus",
    ):
        assert selector in style_css, selector
