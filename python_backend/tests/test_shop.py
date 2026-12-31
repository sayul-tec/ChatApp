"""Regression tests for the ChatApp cosmetic shop and ChatApp+.

SAFETY: these tests use a throwaway temporary SQLite database and fresh
synthetic accounts only.  The live chat.db, live uploads, real secrets and real
payment details are never touched.  Coins are an in-app virtual currency.
"""
from __future__ import annotations

import json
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

SHOP_TEST_DIR = Path(tempfile.mkdtemp(prefix="chatapp-shop-tests-"))
os.environ.setdefault("CHATAPP_DATABASE_URL", f"sqlite:///{(SHOP_TEST_DIR / 'shop.db').as_posix()}")
os.environ.setdefault("CHATAPP_SECRET", "shop-test-secret-never-use-in-production")
os.environ.setdefault("CHATAPP_SHOW_2FA_CODES", "1")

from fastapi.testclient import TestClient  # noqa: E402

from app import shop as shop_store  # noqa: E402
from app.main import app  # noqa: E402

API = "/api/v1"


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


def register(client: TestClient, prefix: str = "shop") -> dict:
    name = f"{prefix}_{uuid.uuid4().hex[:10]}"
    password = "Shop-Test-Pass-123!"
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


def shop_state(client: TestClient, user: dict) -> dict:
    res = client.get(f"{API}/shop", headers=user["headers"])
    assert res.status_code == 200, res.text
    return res.json()


def item_by_id(payload: dict, item_id: str) -> dict:
    return next(item for item in payload["items"] if item["id"] == item_id)


def test_shop_requires_auth_and_lists_all_tabs(client):
    assert client.get(f"{API}/shop").status_code in (401, 403)
    user = register(client)
    payload = shop_state(client, user)

    labels = [tab["label"] for tab in payload["tabs"]]
    assert labels == [
        "ChatApp+ Vault",
        "Themes",
        "Animated Themes",
        "Emoji Packs",
        "Animated Emoji Packs",
        "Animated Profile Pics",
        "Accessories",
    ]
    for tab in payload["tabs"]:
        assert any(item["tab"] == tab["id"] for item in payload["items"]), tab["id"]

    assert payload["currency"]["name"] == "Coins"
    assert payload["currency"]["balance"] == payload["starting_coins"] == 1000
    assert payload["plus"]["active"] is False
    assert payload["plus"]["discount_percent"] == 25
    assert payload["daily"]["available"] is True

    # Free starter items and free emoji packs are usable immediately.
    assert item_by_id(payload, "theme-classic")["owned"] is True
    assert item_by_id(payload, "theme-classic")["equipped"] is True
    starter = item_by_id(payload, "pack-starter")
    assert starter["owned"] is True
    assert starter["kind"] == "emoji_pack"
    assert starter["price"] == 0
    assert any(emoji["id"] == "sticker-wave" for emoji in starter["emojis"])
    assert item_by_id(payload, "theme-aurora")["owned"] is False

    # Custom emojis are sold only as multi-emoji packs, never as singles.
    assert not any(item["kind"] in ("sticker", "animated_sticker") for item in payload["items"])
    packs = [
        item for item in payload["items"]
        if item["kind"] in ("emoji_pack", "animated_emoji_pack")
    ]
    assert len(packs) == 7
    for pack in packs:
        assert pack["emoji_count"] == len(pack["emojis"]) >= 4
        assert pack["token"] == ""
        for emoji in pack["emojis"]:
            assert emoji["token"] == f"[[sticker:{emoji['id']}]]"
    emoji_ids = [emoji["id"] for pack in packs for emoji in pack["emojis"]]
    assert len(emoji_ids) == len(set(emoji_ids))

    # A free animated pack puts animated emojis in the picker without a shop trip.
    free_animated = item_by_id(payload, "apack-starter")
    assert free_animated["owned"] is True
    assert free_animated["price"] == 0
    assert free_animated["animated"] is True
    assert len(free_animated["emojis"]) >= 4
    assert all(emoji["animated"] and emoji["motion"] for emoji in free_animated["emojis"])

    # Every paid item belongs to one of the requested groups (the Vault tab is
    # included free with ChatApp+ instead of being sold for Coins).
    paid_tabs = {item["tab"] for item in payload["items"] if item["price"] > 0}
    assert paid_tabs == {tab["id"] for tab in payload["tabs"]} - {"plus_vault"}
    assert any(item["animated"] and item["kind"] == "animated_theme" for item in payload["items"])
    assert any(item["animated"] and item["kind"] == "animated_emoji_pack" for item in payload["items"])
    assert any(item["animated"] and item["kind"] == "animated_pic" for item in payload["items"])
    assert any(item["kind"] == "accessory" for item in payload["items"])
    vault = [item for item in payload["items"] if item["tab"] == "plus_vault"]
    assert {item["id"] for item in vault} == {
        "ptheme-prime", "apack-plus", "apic-plus", "acc-plus",
    }
    assert all(item["plus_only"] and not item["owned"] and not item["giftable"] for item in vault)
    assert payload["plus"]["gift_price"] == 500
    assert any("Vault" in benefit for benefit in payload["plus"]["benefits"])
    assert any("gift" in benefit.lower() for benefit in payload["plus"]["benefits"])


def test_shop_chatapp_plus_discount_is_applied_server_side(client):
    user = register(client, "plus")
    before = shop_state(client, user)
    aurora_before = item_by_id(before, "theme-aurora")
    assert aurora_before["price"] == 120
    assert aurora_before["final_price"] == 120
    assert aurora_before["discount_percent"] == 0

    res = client.post(f"{API}/shop/plus", headers=user["headers"], json={})
    assert res.status_code == 200, res.text
    plus_payload = res.json()
    assert plus_payload["plus"]["active"] is True
    assert plus_payload["plus"]["expires_at"]
    assert plus_payload["currency"]["balance"] == 1000 - 500

    aurora = item_by_id(plus_payload, "theme-aurora")
    assert aurora["price"] == 120
    assert aurora["final_price"] == 90  # 25% off
    assert aurora["discount_percent"] == 25
    royal = item_by_id(plus_payload, "acc-royal")
    assert royal["price"] == 220
    assert royal["final_price"] == 165
    free = item_by_id(plus_payload, "theme-classic")
    assert free["final_price"] == 0
    assert free["discount_percent"] == 0

    # Client-supplied price fields must be ignored; the server deducts 90 only.
    res = client.post(
        f"{API}/shop/purchase",
        headers=user["headers"],
        json={"item_id": "theme-aurora", "price": 0, "final_price": 0, "discount_percent": 0},
    )
    assert res.status_code == 200, res.text
    bought = res.json()
    assert bought["currency"]["balance"] == 500 - 90
    assert item_by_id(bought, "theme-aurora")["owned"] is True
    assert "25% discount" in bought["message"]

    # Duplicate purchase and unknown item are rejected without charging again.
    assert client.post(f"{API}/shop/purchase", headers=user["headers"],
                       json={"item_id": "theme-aurora"}).status_code == 409
    assert client.post(f"{API}/shop/purchase", headers=user["headers"],
                       json={"item_id": "not-a-real-item"}).status_code == 404
    assert shop_state(client, user)["currency"]["balance"] == 410

    # Equipping requires ownership and a matching slot.
    res = client.post(f"{API}/shop/equip", headers=user["headers"],
                      json={"slot": "theme", "item_id": "theme-aurora"})
    assert res.status_code == 200, res.text
    equipped = res.json()
    assert item_by_id(equipped, "theme-aurora")["equipped"] is True

    unowned = client.post(f"{API}/shop/equip", headers=user["headers"],
                          json={"slot": "accessory", "item_id": "acc-royal"})
    assert unowned.status_code == 403
    mismatch = client.post(f"{API}/shop/equip", headers=user["headers"],
                           json={"slot": "accessory", "item_id": "theme-aurora"})
    assert mismatch.status_code == 400

    # A free default cosmetic can always be equipped or restored.
    res = client.post(f"{API}/shop/equip", headers=user["headers"],
                      json={"slot": "theme", "item_id": "theme-classic"})
    assert res.status_code == 200
    assert item_by_id(res.json(), "theme-classic")["equipped"] is True

    # Public profile exposes only safe visibility cosmetics, including Plus.
    me = client.get(f"{API}/users/me", headers=user["headers"]).json()
    assert me["shop_cosmetics"] == {"plus": True, "frame": "", "accessory": ""}
    viewer = register(client, "viewer")
    profile = client.get(f"{API}/users/{user['id']}", headers=viewer["headers"]).json()
    assert profile["shop_cosmetics"] == me["shop_cosmetics"]


def test_shop_without_plus_pays_full_price_and_rejects_overspending(client):
    user = register(client, "fullprice")
    for item_id in ("atheme-galaxy", "atheme-sakura", "atheme-matrix", "theme-candy"):
        res = client.post(f"{API}/shop/purchase", headers=user["headers"],
                          json={"item_id": item_id})
        assert res.status_code == 200, res.text
    state = shop_state(client, user)
    assert state["currency"]["balance"] == 0
    assert state["plus"]["active"] is False

    rejected = client.post(f"{API}/shop/purchase", headers=user["headers"],
                           json={"item_id": "theme-ocean"})
    assert rejected.status_code == 400
    assert "Not enough" in rejected.json()["detail"]
    assert shop_state(client, user)["currency"]["balance"] == 0
    assert item_by_id(shop_state(client, user), "theme-ocean")["owned"] is False


def test_shop_daily_reward_once_per_day_and_doubled_by_chatapp_plus(client):
    normal = register(client, "daily")
    res = client.post(f"{API}/shop/daily", headers=normal["headers"], json={})
    assert res.status_code == 200, res.text
    normal_state = res.json()
    assert normal_state["currency"]["balance"] == 1040  # +40 base reward
    assert normal_state["daily"]["available"] is False
    assert normal_state["daily"]["claimed_on"]
    again = client.post(f"{API}/shop/daily", headers=normal["headers"], json={})
    assert again.status_code == 409
    assert shop_state(client, normal)["currency"]["balance"] == 1040

    plus = register(client, "dailyplus")
    assert client.post(f"{API}/shop/plus", headers=plus["headers"], json={}).status_code == 200
    res = client.post(f"{API}/shop/daily", headers=plus["headers"], json={})
    assert res.status_code == 200, res.text
    plus_state = res.json()
    assert plus_state["currency"]["balance"] == 1000 - 500 + 80  # 2× daily reward
    assert plus_state["daily"]["available"] is False
    assert plus_state["daily"]["reward"] == plus_state["daily"]["plus_reward"] == 80
    assert plus_state["daily"]["base_reward"] == 40


def test_shop_daily_reward_rejects_wall_clock_jumps(client, monkeypatch):
    user = register(client, "clock")
    base = datetime(2026, 1, 10, 12, 0, 0, tzinfo=timezone.utc)
    wall = [base]
    mono = [1000.0]
    monkeypatch.setattr(shop_store, "_now", lambda: wall[0])
    monkeypatch.setattr(shop_store, "_monotonic", lambda: mono[0])

    first = client.post(f"{API}/shop/daily", headers=user["headers"], json={})
    assert first.status_code == 200, first.text
    assert first.json()["currency"]["balance"] == 1040
    assert first.json()["daily"]["available"] is False
    assert first.json()["daily"]["status"] == "claimed"
    assert first.json()["daily"]["last_claimed_at"]

    # Moving the computer clock forward a day does not bypass the monotonic
    # 24-hour cooldown, so no extra daily coins are granted.
    wall[0] = base + timedelta(days=1)
    mono[0] = 1060.0
    jumped = shop_state(client, user)
    assert jumped["currency"]["balance"] == 1040
    assert jumped["daily"]["available"] is False
    assert jumped["daily"]["status"] == "cooldown"
    assert jumped["daily"]["next_available_at"]
    blocked = client.post(f"{API}/shop/daily", headers=user["headers"], json={})
    assert blocked.status_code == 409
    assert shop_state(client, user)["currency"]["balance"] == 1040

    # Moving the clock backward is also rejected and reports the clock lock.
    wall[0] = base - timedelta(days=2)
    mono[0] = 1120.0
    backward = shop_state(client, user)
    assert backward["daily"]["available"] is False
    assert backward["daily"]["status"] == "clock"
    blocked_clock = client.post(f"{API}/shop/daily", headers=user["headers"], json={})
    assert blocked_clock.status_code == 409
    assert "clock" in blocked_clock.json()["detail"].lower()
    assert shop_state(client, user)["currency"]["balance"] == 1040

    # A genuine full 24 hours on both clocks allows exactly one new claim.
    wall[0] = base + timedelta(days=1, seconds=1)
    mono[0] = 1000.0 + 86401.0
    real_day = client.post(f"{API}/shop/daily", headers=user["headers"], json={})
    assert real_day.status_code == 200, real_day.text
    assert real_day.json()["currency"]["balance"] == 1080
    assert client.post(
        f"{API}/shop/daily", headers=user["headers"], json={}
    ).status_code == 409


def test_shop_cosmetics_are_public_on_profiles(client):
    owner = register(client, "cosmetic")
    for item_id, slot in (("acc-sparkles", "accessory"), ("apic-neon", "animated_pic")):
        res = client.post(f"{API}/shop/purchase", headers=owner["headers"],
                          json={"item_id": item_id})
        assert res.status_code == 200, res.text
        res = client.post(f"{API}/shop/equip", headers=owner["headers"],
                          json={"slot": slot, "item_id": item_id})
        assert res.status_code == 200, res.text

    expected = {"plus": False, "frame": "apic-neon", "accessory": "acc-sparkles"}
    me = client.get(f"{API}/users/me", headers=owner["headers"]).json()
    assert me["shop_cosmetics"] == expected
    viewer = register(client, "cosview")
    profile = client.get(f"{API}/users/{owner['id']}", headers=viewer["headers"]).json()
    assert profile["shop_cosmetics"] == expected

    # Removing an equipped cosmetic clears it from the public payload.
    res = client.post(f"{API}/shop/equip", headers=owner["headers"],
                      json={"slot": "accessory", "item_id": ""})
    assert res.status_code == 200, res.text
    assert res.json()["message"] == "Cosmetic removed."
    profile = client.get(f"{API}/users/{owner['id']}", headers=viewer["headers"]).json()
    assert profile["shop_cosmetics"] == {"plus": False, "frame": "apic-neon", "accessory": ""}


def test_shop_emoji_packs_and_legacy_ownership(client):
    user = register(client, "packs")
    payload = shop_state(client, user)
    party = item_by_id(payload, "pack-party")
    assert party["owned"] is False
    assert party["price"] == 120
    assert [emoji["id"] for emoji in party["emojis"]] == [
        "sticker-party", "sticker-fire", "sticker-star", "sticker-rocket",
    ]

    res = client.post(
        f"{API}/shop/purchase",
        headers=user["headers"],
        json={"item_id": "pack-party"},
    )
    assert res.status_code == 200, res.text
    bought = res.json()
    assert bought["currency"]["balance"] == 1000 - 120
    assert item_by_id(bought, "pack-party")["owned"] is True
    assert bought["owned"] == ["pack-party"]
    # Free packs stay implicitly owned and never appear in the owned list.
    assert "pack-starter" not in bought["owned"]
    assert "apack-starter" not in bought["owned"]
    assert item_by_id(bought, "pack-cozy")["owned"] is False
    assert client.post(
        f"{API}/shop/purchase",
        headers=user["headers"],
        json={"item_id": "pack-party"},
    ).status_code == 409

    # Legacy single-emoji purchases migrate to the pack that now contains them.
    migrated = shop_store._normalize_state({
        "coins": 500,
        "owned": ["sticker-party", "asticker-star", "sticker-heart", "unknown"],
    })
    assert migrated["owned"] == ["apack-glow", "pack-party"]


def test_chatapp_plus_vault_opens_only_while_plus_is_active(client, monkeypatch):
    user = register(client, "vault")
    bystander = register(client, "vaultother")
    payload = shop_state(client, user)
    vault = [item for item in payload["items"] if item["tab"] == "plus_vault"]
    assert {item["id"] for item in vault} == {
        "ptheme-prime", "apack-plus", "apic-plus", "acc-plus",
    }
    for item in vault:
        assert item["plus_only"] is True
        assert item["owned"] is False
        assert item["price"] == 0
        assert item["giftable"] is False
        rejected = client.post(f"{API}/shop/purchase", headers=user["headers"], json={"item_id": item["id"]})
        assert rejected.status_code == 400
        if item["slot"]:
            equip = client.post(f"{API}/shop/equip", headers=user["headers"],
                                json={"slot": item["slot"], "item_id": item["id"]})
            assert equip.status_code == 403
        gift = client.post(f"{API}/shop/gift", headers=user["headers"],
                           json={"item_id": item["id"], "recipient_id": bystander["id"]})
        assert gift.status_code == 400
    assert shop_state(client, user)["currency"]["balance"] == 1000

    res = client.post(f"{API}/shop/plus", headers=user["headers"], json={})
    assert res.status_code == 200, res.text
    plus_payload = res.json()
    assert plus_payload["plus"]["active"] is True
    assert plus_payload["plus"]["gift_price"] == 375
    assert any("Vault" in benefit for benefit in plus_payload["plus"]["benefits"])
    for item in vault:
        assert item_by_id(plus_payload, item["id"])["owned"] is True

    plus_pack = item_by_id(plus_payload, "apack-plus")
    assert plus_pack["owned"] is True and plus_pack["animated"] is True
    assert plus_pack["emoji_count"] == 4
    assert all(emoji["animated"] and emoji["motion"] for emoji in plus_pack["emojis"])

    for item_id, slot in (
        ("ptheme-prime", "animated_theme"),
        ("apic-plus", "animated_pic"),
        ("acc-plus", "accessory"),
    ):
        equipped = client.post(f"{API}/shop/equip", headers=user["headers"],
                               json={"slot": slot, "item_id": item_id})
        assert equipped.status_code == 200, equipped.text
    assert client.get(f"{API}/users/me", headers=user["headers"]).json()["shop_cosmetics"] == {
        "plus": True, "frame": "apic-plus", "accessory": "acc-plus",
    }

    # Once Plus expires, the Vault items stop being owned and equipped.
    future = datetime.now(timezone.utc) + timedelta(days=31)
    monkeypatch.setattr(shop_store, "_now", lambda: future)
    expired = shop_state(client, user)
    assert expired["plus"]["active"] is False
    for item in vault:
        assert item_by_id(expired, item["id"])["owned"] is False
    assert expired["equipped"]["animated_theme"] == ""
    assert expired["equipped"]["animated_pic"] == ""
    assert expired["equipped"]["accessory"] == ""
    profile = client.get(f"{API}/users/{user['id']}", headers=bystander["headers"]).json()
    assert profile["shop_cosmetics"] == {"plus": False, "frame": "", "accessory": ""}
    locked = client.post(f"{API}/shop/equip", headers=user["headers"],
                         json={"slot": "accessory", "item_id": "acc-plus"})
    assert locked.status_code == 403


def test_shop_gifting_paid_item_transfers_ownership_and_notifies(client):
    giver = register(client, "giftfrom")
    recipient = register(client, "giftto")
    bystander = register(client, "giftother")
    before = shop_state(client, giver)
    aurora = item_by_id(before, "theme-aurora")
    assert aurora["giftable"] is True
    assert aurora["gift_price"] == 120
    assert item_by_id(before, "pack-starter")["giftable"] is False

    res = client.post(
        f"{API}/shop/gift",
        headers=giver["headers"],
        json={"item_id": "theme-aurora", "recipient_id": recipient["id"], "message": "  Enjoy   this!  "},
    )
    assert res.status_code == 200, res.text
    data = res.json()
    assert data["currency"]["balance"] == 880
    assert data["gift"] == {
        "item_id": "theme-aurora",
        "item_name": "Aurora Dusk",
        "recipient_id": recipient["id"],
        "recipient_username": recipient["username"],
        "cost": 120,
        "message": "Enjoy this!",
    }
    assert data["gifts"]["sent"][-1]["other_username"] == recipient["username"]
    assert data["gifts"]["sent"][-1]["cost"] == 120

    received = shop_state(client, recipient)
    assert received["currency"]["balance"] == 1000
    assert item_by_id(received, "theme-aurora")["owned"] is True
    assert received["gifts"]["received"][-1]["other_username"] == giver["username"]
    assert received["gifts"]["received"][-1]["message"] == "Enjoy this!"

    notes = client.get(f"{API}/users/me/notifications", headers=recipient["headers"]).json()["notifications"]
    gift_notes = [n for n in notes if n["type"] == "gift"]
    assert len(gift_notes) == 1
    note = gift_notes[0]
    assert note["title"] == "You received a gift!"
    assert f"{giver['username']} gifted you Aurora Dusk!" in note["body"]
    assert "Enjoy this!" in note["body"]
    note_data = json.loads(note["data"])
    assert note_data["gift"] is True
    assert note_data["item_id"] == "theme-aurora"
    assert note_data["gift_tab"] == "themes"
    assert note_data["from_user_id"] == giver["id"]
    assert note_data["from_username"] == giver["username"]
    assert note_data["message"] == "Enjoy this!"

    # The recipient cannot be gifted the same item twice; no extra Coins are taken.
    duplicate = client.post(f"{API}/shop/gift", headers=giver["headers"],
                            json={"item_id": "theme-aurora", "recipient_id": recipient["id"]})
    assert duplicate.status_code == 409
    assert "already owns" in duplicate.json()["detail"]
    assert shop_state(client, giver)["currency"]["balance"] == 880
    assert shop_state(client, recipient)["currency"]["balance"] == 1000

    invalid_cases = [
        ({"item_id": "theme-aurora", "recipient_id": giver["id"]}, 400),
        ({"item_id": "pack-starter", "recipient_id": recipient["id"]}, 400),
        ({"item_id": "acc-plus", "recipient_id": recipient["id"]}, 400),
        ({"item_id": "theme-aurora", "recipient_id": "missing-user"}, 404),
        ({"item_id": "missing-item", "recipient_id": recipient["id"]}, 404),
    ]
    for body, expected in invalid_cases:
        bad = client.post(f"{API}/shop/gift", headers=giver["headers"], json=body)
        assert bad.status_code == expected, (body, bad.text)
    assert shop_state(client, giver)["currency"]["balance"] == 880

    # Blocking either direction prevents gifts from being sent.
    blocked_res = client.post(f"{API}/users/{giver['id']}/block", headers=recipient["headers"], json={})
    assert blocked_res.status_code == 200, blocked_res.text
    blocked = client.post(f"{API}/shop/gift", headers=giver["headers"],
                          json={"item_id": "pack-party", "recipient_id": recipient["id"]})
    assert blocked.status_code == 403
    assert "unavailable" in blocked.json()["detail"].lower()
    assert shop_state(client, giver)["currency"]["balance"] == 880
    assert item_by_id(shop_state(client, recipient), "pack-party")["owned"] is False


def test_shop_gifting_chatapp_plus_extends_and_plus_giver_gets_discount(client):
    giver = register(client, "plusgift")
    recipient = register(client, "plusrecv")
    other = register(client, "plusother")

    base = shop_state(client, giver)
    assert base["plus"]["gift_price"] == 500
    assert item_by_id(base, "theme-aurora")["gift_price"] == 120

    activated = client.post(f"{API}/shop/plus", headers=giver["headers"], json={})
    assert activated.status_code == 200, activated.text
    plus_state = activated.json()
    assert plus_state["currency"]["balance"] == 500
    assert plus_state["plus"]["gift_price"] == 375
    assert item_by_id(plus_state, "theme-aurora")["gift_price"] == 90
    assert any("Vault" in benefit for benefit in plus_state["plus"]["benefits"])
    assert any("Gift ChatApp+ for 375" in benefit for benefit in plus_state["plus"]["benefits"])

    # Paid item gift uses the giver's 25% ChatApp+ discount.
    item_gift = client.post(f"{API}/shop/gift", headers=giver["headers"],
                            json={"item_id": "theme-aurora", "recipient_id": recipient["id"]})
    assert item_gift.status_code == 200, item_gift.text
    item_gift_data = item_gift.json()
    assert item_gift_data["currency"]["balance"] == 410
    assert item_gift_data["gift"]["cost"] == 90
    assert "25% discount" in item_gift_data["message"]

    # Gifting ChatApp+ itself is also discounted for Plus members.
    plus_gift = client.post(
        f"{API}/shop/gift",
        headers=giver["headers"],
        json={"item_id": "plus", "recipient_id": recipient["id"], "message": "Enjoy Plus"},
    )
    assert plus_gift.status_code == 200, plus_gift.text
    plus_gift_data = plus_gift.json()
    assert plus_gift_data["currency"]["balance"] == 35
    assert plus_gift_data["gift"]["item_id"] == "plus"
    assert plus_gift_data["gift"]["cost"] == 375
    assert "25% discount" in plus_gift_data["message"]

    received = shop_state(client, recipient)
    assert received["currency"]["balance"] == 1000
    assert received["plus"]["active"] is True
    assert received["plus"]["gift_price"] == 375
    assert item_by_id(received, "theme-aurora")["owned"] is True
    first_until = shop_store._parse_dt(received["plus"]["expires_at"])
    assert first_until is not None
    assert first_until > datetime.now(timezone.utc) + timedelta(days=29)

    # A non-Plus friend pays full price and adds another 30 days to the same recipient.
    other_gift = client.post(f"{API}/shop/gift", headers=other["headers"],
                             json={"item_id": "plus", "recipient_id": recipient["id"]})
    assert other_gift.status_code == 200, other_gift.text
    assert other_gift.json()["currency"]["balance"] == 500
    assert other_gift.json()["gift"]["cost"] == 500
    extended = shop_state(client, recipient)
    second_until = shop_store._parse_dt(extended["plus"]["expires_at"])
    assert second_until is not None
    added = second_until - first_until
    assert timedelta(days=29, hours=23) < added <= timedelta(days=30, minutes=1)

    notes = client.get(f"{API}/users/me/notifications", headers=recipient["headers"]).json()["notifications"]
    plus_notes = [
        n for n in notes
        if n["type"] == "gift" and json.loads(n["data"]).get("item_id") == "plus"
    ]
    assert len(plus_notes) == 2
    assert any(
        "You received ChatApp+!" in n["title"]
        and "Enjoy Plus" in n["body"]
        and json.loads(n["data"]).get("gift_tab") == "plus_vault"
        for n in plus_notes
    )

    # Without enough Coins the gift is rejected and the recipient's Plus is unchanged.
    poor = client.post(f"{API}/shop/gift", headers=giver["headers"],
                       json={"item_id": "plus", "recipient_id": recipient["id"]})
    assert poor.status_code == 400
    assert "Not enough" in poor.json()["detail"]
    assert shop_state(client, giver)["currency"]["balance"] == 35
    assert shop_state(client, recipient)["plus"]["expires_at"] == extended["plus"]["expires_at"]


def test_shop_frontend_hooks_exist():
    web = BASE / "web"
    index = (web / "index.html").read_text(encoding="utf-8")
    app_js = (web / "app.js").read_text(encoding="utf-8")
    style_css = (web / "style.css").read_text(encoding="utf-8")

    assert 'id="shopModal"' in index
    assert 'id="shopTabs"' in index
    assert 'id="shopBtn"' in index
    assert 'id="sidebarShopBtn"' in index
    assert 'id="bottomNavShopBtn"' in index
    assert 'data-nav="shop"' in index
    assert 'data-mobile-action="shop"' in index
    assert 'class="emoji-picker hidden"' in index
    assert 'id="shopGiftModal"' in index
    assert 'id="shopGiftClose"' in index
    assert 'id="shopGiftBody"' in index
    assert 'id="giftTitle"' in index
    for hook in ("function openShop", "function renderShop", "function applyShopCosmetics",
                 "function shopEmojiById", "function isEmojiPack", "function openEmojiPicker",
                 "function renderEmojiPicker", "insertIntoComposer",
                 "shopUserBadgesHtml", "shopStickerHtml", "[[sticker:", "ChatApp+",
                 "data-shop-tab", "data-shop-action=\"buy\"", "data-shop-action=\"daily\"",
                 "data-shop-action=\"open-pack\"", "data-emoji-tab", "data-emoji-insert",
                 "data-emoji-shop", "const avatarInitial = esc(initial(",
                 "function openGiftModal", "function closeGiftModal", "function sendGift",
                 "function onGiftInput", "function pickGiftRecipient", "function giftTargetInfo",
                 "function renderGiftResults", "function giftHistoryHtml",
                 "data-shop-action=\"gift\"", "data-item-id=\"plus\"", "data-gift-confirm",
                 "data-gift-pick", "data-gift-clear", "/shop/gift", "gift_tab",
                 "shop-plus-name", "shopGiftModal", "giftDraft", "item.plus_only",
                 "item.giftable", "shop-vault-chip",
                 "function shopEmojiLookup", "function ownsShopEmoji",
                 "function shopStickerLockedHtml", "shopStickerLockedHtml(id)",
                 "shopStickerHtml(id, true)",
                 "member-name", "profile-plus",
                 "function loadServerFolders", "function groupServers",
                 "function openFolderModal", "function saveServerFolder",
                 "function dissolveServerFolder", "folderDisplayColor",
                 "data-folder-swatch", "/users/me/server-folders/group"):
        assert hook in app_js, hook
    assert 'id="folderModal"' in index
    assert 'id="folderModalBody"' in index
    assert "shopStickerHtml(id) || full" not in app_js
    assert "shopStickerHtml(id, true) || full" not in app_js
    assert "const initial = esc(initial(" not in app_js
    for selector in (".shop-card", ".shop-theme-theme-aurora", ".shop-frame-apic-neon",
                     ".shop-sticker-render.is-animated.st-sparkle", "@keyframes shopBgFlow",
                     "prefers-reduced-motion", ".emoji-picker-tabs", ".emoji-picker-grid",
                     ".shop-preview-pack", ".shop-pack-count", ".shop-head-btn",
                     ".shop-plus-name", ".shop-theme-ptheme-prime", ".shop-frame-apic-plus",
                     ".shop-vault-chip", ".shop-item.plus-vault-item", ".shop-gift-btn",
                     ".gift-card", ".gift-results", ".gift-result", ".gift-history",
                     "@keyframes shopFramePlus", "@keyframes shopNameShine",
                     ".rail-folder", ".folder-swatch", ".folder-color-locked",
                     ".member .shop-plus-name", ".profile-card.profile-plus",
                     ".shop-sticker-locked"):
        assert selector in style_css, selector
