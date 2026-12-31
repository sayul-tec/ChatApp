"""ChatApp cosmetic shop and ChatApp+ membership.

The shop catalogue is static application data.  Per-user wallets, purchases,
equipped cosmetics and ChatApp+ membership are stored as one JSON document per
user in the existing ``app_settings`` table.  This deliberately avoids a schema
change so older local databases that already pass startup validation continue
to work after the application is updated.

All prices and the ChatApp+ 25% discount are calculated server-side.  Coins are
an in-app virtual currency for this local shop; no real-money payment provider
is contacted and no real payment details are collected.
"""
from __future__ import annotations

import json
import math
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from . import models

CURRENCY_NAME = "Coins"
CURRENCY_ICON = "🪙"
STARTING_COINS = 1000
DAILY_REWARD = 40
PLUS_DAILY_REWARD = 80
DAILY_COOLDOWN_SECONDS = 24 * 60 * 60
PLUS_PRICE = 500
PLUS_DURATION_DAYS = 30
PLUS_DISCOUNT_PERCENT = 25
FREE_FOLDER_LIMIT = 5
PLUS_FOLDER_LIMIT = 25
MAX_COINS = 1_000_000_000

SETTING_PREFIX = "shop_user_"
EQUIP_SLOTS = ("theme", "animated_theme", "animated_pic", "accessory")
SLOT_KINDS = {
    "theme": "theme",
    "animated_theme": "animated_theme",
    "animated_pic": "animated_pic",
    "accessory": "accessory",
}

# Serialise read-modify-write operations inside this process.  The launcher
# runs one local application process; this also protects TestClient threads.
_STORE_LOCK = threading.RLock()

TABS: tuple[dict[str, str], ...] = (
    {
        "id": "plus_vault",
        "label": "ChatApp+ Vault",
        "icon": "👑",
        "subtitle": "Exclusive rewards included free while ChatApp+ is active.",
    },
    {
        "id": "themes",
        "label": "Themes",
        "icon": "🎨",
        "subtitle": "Colorful looks for your whole ChatApp.",
    },
    {
        "id": "animated_themes",
        "label": "Animated Themes",
        "icon": "✨",
        "subtitle": "Living backgrounds and glowing accents.",
    },
    {
        "id": "stickers",
        "label": "Emoji Packs",
        "icon": "😄",
        "subtitle": "Emoji packs you can use right from the emoji picker.",
    },
    {
        "id": "animated_stickers",
        "label": "Animated Emoji Packs",
        "icon": "🌈",
        "subtitle": "Animated emoji packs with extra motion and sparkle.",
    },
    {
        "id": "animated_pics",
        "label": "Animated Profile Pics",
        "icon": "🖼️",
        "subtitle": "Animated avatar frames and auras.",
    },
    {
        "id": "accessories",
        "label": "Accessories",
        "icon": "👑",
        "subtitle": "Name badges and flair for your profile.",
    },
)


def _item(
    item_id: str,
    tab: str,
    kind: str,
    name: str,
    description: str,
    price: int,
    rarity: str,
    icon: str,
    *,
    slot: str = "",
    style: str = "",
    motion: str = "",
    token: str | None = None,
    animated: bool = False,
    plus_only: bool = False,
    emojis: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    return {
        "id": item_id,
        "tab": tab,
        "kind": kind,
        "slot": slot,
        "name": name,
        "description": description,
        "price": int(price),
        "rarity": rarity,
        "icon": icon,
        "style": style or item_id,
        "motion": motion,
        "token": token if token is not None else f"[[sticker:{item_id}]]",
        "animated": bool(animated),
        "plus_only": bool(plus_only),
        "emojis": [dict(emoji) for emoji in (emojis or ())],
    }


def _emoji(
    emoji_id: str,
    name: str,
    icon: str,
    *,
    motion: str = "",
    animated: bool = False,
) -> dict[str, Any]:
    return {
        "id": emoji_id,
        "name": name,
        "icon": icon,
        "motion": motion,
        "animated": bool(animated),
        "token": f"[[sticker:{emoji_id}]]",
    }


def _pack(
    item_id: str,
    tab: str,
    kind: str,
    name: str,
    description: str,
    price: int,
    rarity: str,
    icon: str,
    emojis: list[dict[str, Any]],
    *,
    plus_only: bool = False,
) -> dict[str, Any]:
    return _item(
        item_id,
        tab,
        kind,
        name,
        description,
        price,
        rarity,
        icon,
        token="",
        animated=(kind == "animated_emoji_pack"),
        plus_only=plus_only,
        emojis=emojis,
    )


ITEMS: tuple[dict[str, Any], ...] = (
    # ---------------- ChatApp+ Vault (included while Plus is active) ----------------
    _item(
        "ptheme-prime", "plus_vault", "animated_theme", "Plus Prime",
        "An exclusive golden-and-violet aurora with drifting starlight, only in the ChatApp+ Vault.",
        0, "legendary", "👑", slot="animated_theme", animated=True, style="ptheme-prime", plus_only=True,
    ),
    _pack(
        "apack-plus", "plus_vault", "animated_emoji_pack", "Plus Golden Pack",
        "Four shimmering animated emojis reserved for ChatApp+ members.", 0, "legendary", "👑",
        [
            _emoji("asticker-crown", "Crown", "👑", motion="sparkle", animated=True),
            _emoji("asticker-gem", "Gem", "💎", motion="sparkle", animated=True),
            _emoji("asticker-gift", "Gift", "🎁", motion="bounce", animated=True),
            _emoji("asticker-trophy", "Trophy", "🏆", motion="star", animated=True),
        ],
        plus_only=True,
    ),
    _item(
        "apic-plus", "plus_vault", "animated_pic", "Plus Crown Halo",
        "A radiant gold-and-violet halo with orbiting sparkles, exclusive to ChatApp+.",
        0, "legendary", "👑", slot="animated_pic", motion="gold", animated=True, plus_only=True,
    ),
    _item(
        "acc-plus", "plus_vault", "accessory", "Plus Crown",
        "The exclusive animated ChatApp+ crown for your name.",
        0, "legendary", "👑", slot="accessory", style="acc-royal", motion="royal", animated=True, plus_only=True,
    ),
    # ---------------- themes ----------------
    _item("theme-classic", "themes", "theme", "Classic Cyan", "The original ChatApp neon-cyan look.", 0, "common", "💠", slot="theme", style="theme-classic"),
    _item("theme-aurora", "themes", "theme", "Aurora Dusk", "Deep violet panels with teal and lavender highlights.", 120, "rare", "🌌", slot="theme"),
    _item("theme-sunset", "themes", "theme", "Sunset Drive", "Warm coral, amber and plum colors for late-night chats.", 140, "rare", "🌅", slot="theme"),
    _item("theme-ocean", "themes", "theme", "Deep Ocean", "Cool navy and electric cyan surfaces.", 140, "rare", "🌊", slot="theme"),
    _item("theme-forest", "themes", "theme", "Emerald Grove", "Dark forest greens with a bright leaf accent.", 160, "epic", "🌲", slot="theme"),
    _item("theme-candy", "themes", "theme", "Cotton Candy", "Sweet pink and lilac with a soft violet glow.", 160, "epic", "🍭", slot="theme"),
    # ---------------- animated themes ----------------
    _item("atheme-neon", "animated_themes", "animated_theme", "Neon Pulse", "Cyan and hot-pink energy that slowly breathes.", 240, "epic", "⚡", slot="animated_theme", animated=True, style="atheme-neon"),
    _item("atheme-aurora", "animated_themes", "animated_theme", "Aurora Flow", "Green, blue and violet lights drifting across the app.", 260, "epic", "🌌", slot="animated_theme", animated=True),
    _item("atheme-matrix", "animated_themes", "animated_theme", "Matrix Rain", "Emerald glow with shifting digital scanlines.", 260, "epic", "🟩", slot="animated_theme", animated=True),
    _item("atheme-sakura", "animated_themes", "animated_theme", "Sakura Drift", "Soft rose petals and a gentle pink shimmer.", 280, "legendary", "🌸", slot="animated_theme", animated=True),
    _item("atheme-galaxy", "animated_themes", "animated_theme", "Galaxy Spin", "A slowly rotating star-field of indigo and magenta.", 300, "legendary", "🪐", slot="animated_theme", animated=True),
    # ---------------- emoji packs (sold as packs, never single emojis) ----------------
    _pack(
        "pack-starter", "stickers", "emoji_pack", "Starter Emoji Pack",
        "Four friendly classics to get your chats started.", 0, "common", "😄",
        [
            _emoji("sticker-wave", "Wave", "👋"),
            _emoji("sticker-heart", "Big Heart", "❤️"),
            _emoji("sticker-laugh", "LOL", "😂"),
            _emoji("sticker-cat", "Kitty", "🐱"),
        ],
    ),
    _pack(
        "pack-party", "stickers", "emoji_pack", "Party Emoji Pack",
        "Party pop, fire, superstar and rocket in one pack.", 120, "rare", "🥳",
        [
            _emoji("sticker-party", "Party Pop", "🥳"),
            _emoji("sticker-fire", "Fire", "🔥"),
            _emoji("sticker-star", "Superstar", "🌟"),
            _emoji("sticker-rocket", "Rocket", "🚀"),
        ],
    ),
    _pack(
        "pack-cozy", "stickers", "emoji_pack", "Cozy Emoji Pack",
        "Chill vibes: moon, coffee, tunes and a turtle.", 140, "epic", "🌙",
        [
            _emoji("sticker-moon", "Moon", "🌙"),
            _emoji("sticker-coffee", "Coffee", "☕"),
            _emoji("sticker-headphones", "Tunes", "🎧"),
            _emoji("sticker-turtle", "Turtle", "🐢"),
        ],
    ),
    # ---------------- animated emoji packs ----------------
    _pack(
        "apack-starter", "animated_stickers", "animated_emoji_pack", "Free Animated Pack",
        "Animated sparkle, bouncing heart, rainbow and party free for everyone.", 0, "common", "✨",
        [
            _emoji("asticker-sparkle", "Sparkle", "✨", motion="sparkle", animated=True),
            _emoji("asticker-bounce", "Bouncy Heart", "💖", motion="bounce", animated=True),
            _emoji("asticker-rainbow", "Rainbow", "🌈", motion="rainbow", animated=True),
            _emoji("asticker-party", "Party Time", "🎉", motion="bounce", animated=True),
        ],
    ),
    _pack(
        "apack-fire", "animated_stickers", "animated_emoji_pack", "Blazing Animated Pack",
        "Flickering fire, a zooming rocket, lightning and a comet.", 160, "epic", "🔥",
        [
            _emoji("asticker-fire", "Blazing", "🔥", motion="fire", animated=True),
            _emoji("asticker-rocket", "Blast Off", "🚀", motion="rocket", animated=True),
            _emoji("asticker-bolt", "Voltage", "⚡", motion="sparkle", animated=True),
            _emoji("asticker-comet", "Comet", "☄️", motion="rocket", animated=True),
        ],
    ),
    _pack(
        "apack-glow", "animated_stickers", "animated_emoji_pack", "Galaxy Glow Pack",
        "Shooting star, moonlight, love spark and a glowing planet.", 180, "legendary", "🌠",
        [
            _emoji("asticker-star", "Shooting Star", "🌠", motion="star", animated=True),
            _emoji("asticker-moon", "Moonlight", "🌙", motion="sparkle", animated=True),
            _emoji("asticker-heart", "Love Spark", "💝", motion="bounce", animated=True),
            _emoji("asticker-planet", "Planet", "🪐", motion="star", animated=True),
        ],
    ),
    # ---------------- animated profile pics ----------------
    _item("apic-neon", "animated_pics", "animated_pic", "Neon Orbit", "A pulsing cyan and magenta avatar ring.", 160, "rare", "💠", slot="animated_pic", motion="neon", animated=True),
    _item("apic-fire", "animated_pics", "animated_pic", "Blaze Aura", "Warm embers flicker around your avatar.", 180, "epic", "🔥", slot="animated_pic", motion="fire", animated=True),
    _item("apic-frost", "animated_pics", "animated_pic", "Frost Halo", "An icy blue glow that shimmers softly.", 180, "epic", "❄️", slot="animated_pic", motion="frost", animated=True),
    _item("apic-galaxy", "animated_pics", "animated_pic", "Galaxy Ring", "A rotating purple-blue cosmic aura.", 200, "epic", "🌌", slot="animated_pic", motion="galaxy", animated=True),
    _item("apic-gold", "animated_pics", "animated_pic", "Golden Glow", "A bright golden shimmer for your avatar.", 200, "epic", "🌟", slot="animated_pic", motion="gold", animated=True),
    _item("apic-blossom", "animated_pics", "animated_pic", "Blossom Pulse", "Soft pink petals pulsing around your picture.", 220, "legendary", "🌸", slot="animated_pic", motion="blossom", animated=True),
    # ---------------- accessories ----------------
    _item("acc-sparkles", "accessories", "accessory", "Sparkle Crown", "A tiny crown with a soft sparkle.", 120, "rare", "👑", slot="accessory", motion="sparkle"),
    _item("acc-halo", "accessories", "accessory", "Angel Halo", "A glowing halo for your name.", 140, "rare", "😇", slot="accessory", motion="float"),
    _item("acc-cat", "accessories", "accessory", "Kitty Ears", "Purr-fect little cat ears beside your name.", 140, "rare", "🐱", slot="accessory", motion="twitch"),
    _item("acc-shades", "accessories", "accessory", "Cool Shades", "Instant cool points for your profile.", 160, "epic", "😎", slot="accessory"),
    _item("acc-wings", "accessories", "accessory", "Crystal Wings", "Sparkling crystal wings for your name.", 180, "epic", "🪽", slot="accessory", motion="sparkle"),
    _item("acc-royal", "accessories", "accessory", "Royal Crown", "Animated royal crown with golden glow.", 220, "legendary", "👑", slot="accessory", motion="royal", animated=True),
)

ITEM_BY_ID: dict[str, dict[str, Any]] = {item["id"]: item for item in ITEMS}
EMOJI_BY_ID: dict[str, dict[str, Any]] = {
    emoji["id"]: emoji for item in ITEMS for emoji in item.get("emojis", ())
}
TAB_IDS = {tab["id"] for tab in TABS}

# Older builds sold individual emojis.  Preserve paid ownership by mapping those
# legacy ids to the pack that now contains the emoji.  Legacy ids that moved
# into a free pack need no mapping because that pack is owned by everyone.
LEGACY_ITEM_TO_PACK: dict[str, str] = {
    "sticker-party": "pack-party",
    "sticker-fire": "pack-party",
    "sticker-star": "pack-party",
    "sticker-rocket": "pack-party",
    "asticker-fire": "apack-fire",
    "asticker-rocket": "apack-fire",
    "asticker-star": "apack-glow",
}


def setting_key(user_id: str) -> str:
    return f"{SETTING_PREFIX}{user_id}"


def _fresh_state() -> dict[str, Any]:
    return {
        "coins": STARTING_COINS,
        "owned": [],
        "equipped": {
            "theme": "theme-classic",
            "animated_theme": "",
            "animated_pic": "",
            "accessory": "",
        },
        "plus_until": "",
        "last_daily": "",
        "last_daily_at": "",
        "last_daily_ts": 0.0,
        "last_daily_mono": 0.0,
        "gifts_sent": [],
        "gifts_received": [],
    }


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _monotonic() -> float:
    """Monotonic clock used to reject wall-clock jumps between daily claims."""
    return time.monotonic()


def _parse_dt(value: object) -> datetime | None:
    if not value:
        return None
    try:
        text = str(value).strip().replace("Z", "+00:00")
        dt = datetime.fromisoformat(text)
    except (TypeError, ValueError):
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _iso(dt: datetime | None) -> str:
    if dt is None:
        return ""
    return dt.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _load_json(row: models.AppSetting | None) -> Any:
    if row is None:
        return None
    try:
        return json.loads(row.value or "{}")
    except (TypeError, ValueError):
        return None


def _owned_paid_set(raw: object) -> set[str]:
    owned: set[str] = set()
    if not isinstance(raw, list):
        return owned
    for value in raw:
        item_id = LEGACY_ITEM_TO_PACK.get(str(value)[:80], str(value)[:80])
        item = ITEM_BY_ID.get(item_id)
        if item and item["price"] > 0:
            owned.add(item_id)
    return owned


def _clean_gift_log(raw: object, limit: int = 20) -> list[dict[str, Any]]:
    """Keep only small, display-safe gift history records in the JSON state."""
    entries: list[dict[str, Any]] = []
    if not isinstance(raw, list):
        return entries
    for item in raw[-limit:]:
        if not isinstance(item, dict):
            continue
        clean = {
            "item_id": str(item.get("item_id") or "")[:80],
            "item_name": str(item.get("item_name") or "")[:120],
            "other_id": str(item.get("other_id") or "")[:80],
            "other_username": str(item.get("other_username") or "")[:80],
            "message": _clean_gift_note(item.get("message")),
            "at": str(item.get("at") or "")[:40],
        }
        if "cost" in item:
            try:
                clean["cost"] = max(0, min(int(item.get("cost") or 0), MAX_COINS))
            except (TypeError, ValueError):
                clean["cost"] = 0
        if clean["item_id"] or clean["item_name"]:
            entries.append(clean)
    return entries


def _clean_gift_note(value: object) -> str:
    return " ".join(str(value or "").split())[:160]


def _normalize_state(raw: object) -> dict[str, Any]:
    source = raw if isinstance(raw, dict) else {}
    state = _fresh_state()

    coins_raw = source.get("coins", STARTING_COINS)
    try:
        coins = int(coins_raw)
    except (TypeError, ValueError):
        coins = STARTING_COINS
    state["coins"] = max(0, min(coins, MAX_COINS))

    owned = _owned_paid_set(source.get("owned"))
    state["owned"] = sorted(owned)

    plus_dt = _parse_dt(source.get("plus_until"))
    state["plus_until"] = _iso(plus_dt) if plus_dt else ""
    plus_active_now = bool(plus_dt and plus_dt > _now())

    equipped_source = source.get("equipped")
    equipped_source = equipped_source if isinstance(equipped_source, dict) else {}
    normalized_equipped: dict[str, str] = {}
    for slot in EQUIP_SLOTS:
        if slot in equipped_source:
            candidate = str(equipped_source.get(slot) or "")[:80]
        else:
            candidate = "theme-classic" if slot == "theme" and not isinstance(source.get("equipped"), dict) else ""
            if slot == "theme" and isinstance(source.get("equipped"), dict):
                candidate = ""
        item = ITEM_BY_ID.get(candidate)
        valid = bool(
            item
            and item.get("slot") == slot
            and (
                plus_active_now
                if item.get("plus_only")
                else (item["price"] == 0 or item["id"] in owned)
            )
        )
        normalized_equipped[slot] = candidate if valid else ""
    state["equipped"] = normalized_equipped

    last_daily = str(source.get("last_daily") or "")
    state["last_daily"] = last_daily[:10] if len(last_daily) >= 10 else ""

    last_daily_dt = _parse_dt(source.get("last_daily_at"))
    try:
        last_daily_ts = float(source.get("last_daily_ts") or 0)
    except (TypeError, ValueError):
        last_daily_ts = 0.0
    if not math.isfinite(last_daily_ts) or last_daily_ts <= 0:
        last_daily_ts = 0.0
    if last_daily_ts <= 0 and last_daily_dt is not None:
        last_daily_ts = last_daily_dt.timestamp()
    if last_daily_ts > 0:
        if last_daily_dt is None:
            last_daily_dt = datetime.fromtimestamp(last_daily_ts, tz=timezone.utc)
        if not state["last_daily"]:
            state["last_daily"] = last_daily_dt.date().isoformat()
        state["last_daily_at"] = _iso(last_daily_dt)
        state["last_daily_ts"] = last_daily_ts
    else:
        state["last_daily_at"] = ""
        state["last_daily_ts"] = 0.0

    try:
        last_daily_mono = float(source.get("last_daily_mono") or 0)
    except (TypeError, ValueError):
        last_daily_mono = 0.0
    state["last_daily_mono"] = (
        last_daily_mono
        if math.isfinite(last_daily_mono) and last_daily_mono > 0
        else 0.0
    )
    state["gifts_sent"] = _clean_gift_log(source.get("gifts_sent"))
    state["gifts_received"] = _clean_gift_log(source.get("gifts_received"))
    return state


def _daily_status(
    state: dict[str, Any],
    *,
    now: datetime | None = None,
    mono: float | None = None,
) -> dict[str, Any]:
    """Return whether the daily reward is claimable right now.

    A daily claim requires a full 24 hours on BOTH the UTC wall clock and the
    monotonic clock (when the process/boot monotonic anchor is still valid).
    Moving the computer's date forward therefore cannot grant extra rewards,
    while moving it backward keeps the reward locked until the stored wall
    timestamp plus the cooldown has passed.
    """
    now = now or _now()
    mono = _monotonic() if mono is None else float(mono)
    today = now.date().isoformat()
    last_date = str(state.get("last_daily") or "")
    try:
        last_ts = float(state.get("last_daily_ts") or 0)
    except (TypeError, ValueError):
        last_ts = 0.0
    try:
        last_mono = float(state.get("last_daily_mono") or 0)
    except (TypeError, ValueError):
        last_mono = 0.0

    # Legacy rows only stored a calendar date; preserve one-claim-per-date
    # until the next claim upgrades the row with trusted timing anchors.
    if not math.isfinite(last_ts) or last_ts <= 0:
        claimed_today = bool(last_date and last_date == today)
        return {
            "available": not claimed_today,
            "status": "claimed" if claimed_today else "available",
            "next_available_at": "",
        }

    now_ts = now.timestamp()
    wall_elapsed = now_ts - last_ts
    next_candidates = [last_ts + DAILY_COOLDOWN_SECONDS]
    mono_elapsed: float | None = None
    if math.isfinite(last_mono) and last_mono > 0:
        if mono >= last_mono:
            mono_elapsed = mono - last_mono
            if mono_elapsed < DAILY_COOLDOWN_SECONDS:
                # Project when the monotonic cooldown ends in wall-clock terms.
                next_candidates.append(
                    now_ts + (DAILY_COOLDOWN_SECONDS - mono_elapsed)
                )
        else:
            # Monotonic timestamps reset after a reboot; fall back to wall time.
            mono_elapsed = None

    next_ts = max(next_candidates)
    next_iso = _iso(datetime.fromtimestamp(next_ts, tz=timezone.utc))
    if wall_elapsed < 0:
        return {
            "available": False,
            "status": "clock",
            "next_available_at": next_iso,
        }
    if last_date and last_date == today:
        return {
            "available": False,
            "status": "claimed",
            "next_available_at": next_iso,
        }
    if wall_elapsed < DAILY_COOLDOWN_SECONDS:
        return {
            "available": False,
            "status": "cooldown",
            "next_available_at": next_iso,
        }
    if mono_elapsed is not None and mono_elapsed < DAILY_COOLDOWN_SECONDS:
        return {
            "available": False,
            "status": "cooldown",
            "next_available_at": next_iso,
        }
    return {
        "available": True,
        "status": "available",
        "next_available_at": "",
    }


def _plus_active(state: dict[str, Any]) -> bool:
    until = _parse_dt(state.get("plus_until"))
    return bool(until and until > _now())


def _owns(state: dict[str, Any], item: dict[str, Any]) -> bool:
    if item.get("plus_only"):
        return _plus_active(state)
    return item["price"] == 0 or item["id"] in set(state.get("owned") or [])


def _price_with_discount(item: dict[str, Any], plus_active: bool) -> int:
    base = int(item.get("price") or 0)
    if base <= 0:
        return 0
    if not plus_active:
        return base
    return base * (100 - PLUS_DISCOUNT_PERCENT) // 100


def _plus_with_benefits(plus_active: bool) -> dict[str, Any]:
    gift_price = _price_with_discount({"price": PLUS_PRICE}, plus_active)
    gift_note = " (25% member discount applied)" if gift_price < PLUS_PRICE else ""
    return {
        "benefits": [
            f"25% off every paid shop item and gift you send",
            f"2× daily Coins — {PLUS_DAILY_REWARD} per day instead of {DAILY_REWARD}",
            "ChatApp+ Vault: exclusive animated theme, emoji pack, avatar frame and accessory",
            "Golden animated username in chat and member lists, plus a glowing Plus profile card",
            f"Colored server folders (presets and custom colors) and up to {PLUS_FOLDER_LIMIT} folders instead of {FREE_FOLDER_LIMIT}",
            f"Gift ChatApp+ for {gift_price} {CURRENCY_NAME}{gift_note}",
        ],
        "gift_price": gift_price,
    }


def _load_state(db: Session, user_id: str, *, create: bool = True) -> tuple[dict[str, Any], models.AppSetting | None]:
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
            return _normalize_state(state), row
    return _normalize_state(_load_json(row)), row


def _write_state(row: models.AppSetting, state: dict[str, Any]) -> None:
    row.value = json.dumps(state, ensure_ascii=False)
    row.updated_at = models.utcnow()


def _save_state(db: Session, row: models.AppSetting, state: dict[str, Any]) -> None:
    _write_state(row, state)
    try:
        db.commit()
    except Exception:
        db.rollback()
        raise


def _serialize_item(item: dict[str, Any], state: dict[str, Any], plus_active: bool) -> dict[str, Any]:
    price = int(item["price"])
    plus_only = bool(item.get("plus_only"))
    final_price = 0 if plus_only else _price_with_discount(item, plus_active)
    giftable = bool(price > 0 and not plus_only)
    slot = item.get("slot") or ""
    return {
        "id": item["id"],
        "tab": item["tab"],
        "kind": item["kind"],
        "slot": slot,
        "name": item["name"],
        "description": item["description"],
        "price": price,
        "final_price": final_price,
        "discount_percent": PLUS_DISCOUNT_PERCENT if plus_active and price > 0 else 0,
        "owned": _owns(state, item),
        "equipped": bool(slot and state["equipped"].get(slot) == item["id"] and _owns(state, item)),
        "plus_only": plus_only,
        "giftable": giftable,
        "gift_price": final_price if giftable else 0,
        "rarity": item["rarity"],
        "icon": item["icon"],
        "style": item["style"],
        "motion": item["motion"],
        "token": item["token"],
        "animated": item["animated"],
        "emojis": [dict(emoji) for emoji in (item.get("emojis") or ())],
        "emoji_count": len(item.get("emojis") or ()),
    }


def payload_for_state(state: dict[str, Any]) -> dict[str, Any]:
    plus_active = _plus_active(state)
    daily_status = _daily_status(state)
    plus_until = _parse_dt(state.get("plus_until"))
    items = [_serialize_item(item, state, plus_active) for item in ITEMS]
    plus_bonus = _plus_with_benefits(plus_active)
    return {
        "currency": {
            "name": CURRENCY_NAME,
            "icon": CURRENCY_ICON,
            "balance": int(state["coins"]),
        },
        "starting_coins": STARTING_COINS,
        "plus": {
            "active": plus_active,
            "expires_at": _iso(plus_until) if plus_until else "",
            "price": PLUS_PRICE,
            "gift_price": plus_bonus["gift_price"],
            "duration_days": PLUS_DURATION_DAYS,
            "discount_percent": PLUS_DISCOUNT_PERCENT,
            "benefits": plus_bonus["benefits"],
        },
        "daily": {
            "available": daily_status["available"],
            "status": daily_status["status"],
            "next_available_at": daily_status["next_available_at"],
            "reward": PLUS_DAILY_REWARD if plus_active else DAILY_REWARD,
            "base_reward": DAILY_REWARD,
            "plus_reward": PLUS_DAILY_REWARD,
            "claimed_on": state.get("last_daily") or "",
            "last_claimed_at": state.get("last_daily_at") or "",
        },
        "tabs": [dict(tab) for tab in TABS],
        "items": items,
        "owned": list(state.get("owned") or []),
        "equipped": dict(state.get("equipped") or {}),
        "gifts": {
            "sent": list(state.get("gifts_sent") or []),
            "received": list(state.get("gifts_received") or []),
        },
    }


def get_shop_payload(db: Session, user_id: str) -> dict[str, Any]:
    with _STORE_LOCK:
        state, _row = _load_state(db, user_id, create=True)
        return payload_for_state(state)


def purchase_item(db: Session, user_id: str, item_id: str) -> dict[str, Any]:
    item_id = str(item_id or "").strip()
    item = ITEM_BY_ID.get(item_id)
    if item is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Shop item not found")
    with _STORE_LOCK:
        state, row = _load_state(db, user_id, create=True)
        if item.get("plus_only"):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="ChatApp+ Vault items are included automatically while ChatApp+ is active",
            )
        if item["price"] <= 0:
            return {**payload_for_state(state), "message": f"{item['name']} is free and ready to use."}
        if item_id in state["owned"]:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="You already own this item")
        plus_active = _plus_active(state)
        cost = _price_with_discount(item, plus_active)
        if state["coins"] < cost:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Not enough {CURRENCY_NAME}: need {cost}, you have {state['coins']}",
            )
        state["coins"] -= cost
        state["owned"] = sorted(set(state["owned"]) | {item_id})
        _save_state(db, row, state)
        saved_label = f" for {cost} {CURRENCY_NAME}"
        if plus_active:
            saved_label += f" (ChatApp+ {PLUS_DISCOUNT_PERCENT}% discount applied)"
        return {**payload_for_state(state), "message": f"Purchased {item['name']}{saved_label}."}


def activate_plus(db: Session, user_id: str) -> dict[str, Any]:
    with _STORE_LOCK:
        state, row = _load_state(db, user_id, create=True)
        if state["coins"] < PLUS_PRICE:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Not enough {CURRENCY_NAME}: ChatApp+ costs {PLUS_PRICE}, you have {state['coins']}",
            )
        now = _now()
        old_until = _parse_dt(state.get("plus_until"))
        extending = bool(old_until and old_until > now)
        base = old_until if extending else now
        state["coins"] -= PLUS_PRICE
        state["plus_until"] = _iso(base + timedelta(days=PLUS_DURATION_DAYS))
        _save_state(db, row, state)
        action = "extended" if extending else "activated"
        return {
            **payload_for_state(state),
            "message": f"ChatApp+ {action} for {PLUS_DURATION_DAYS} days!",
        }


def claim_daily(db: Session, user_id: str) -> dict[str, Any]:
    with _STORE_LOCK:
        state, row = _load_state(db, user_id, create=True)
        now = _now()
        mono = _monotonic()
        daily_status = _daily_status(state, now=now, mono=mono)
        if not daily_status["available"]:
            if daily_status["status"] == "claimed":
                detail = "Daily reward already claimed today"
            elif daily_status["status"] == "clock":
                detail = (
                    "Daily reward locked because the system clock was changed. "
                    "Restore the correct date and time and try again later."
                )
            else:
                detail = "Daily reward cooldown active. Try again later."
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=detail,
            )
        plus_active = _plus_active(state)
        reward = PLUS_DAILY_REWARD if plus_active else DAILY_REWARD
        state["coins"] = min(MAX_COINS, int(state["coins"]) + reward)
        state["last_daily"] = now.date().isoformat()
        state["last_daily_at"] = _iso(now)
        state["last_daily_ts"] = now.timestamp()
        state["last_daily_mono"] = mono
        _save_state(db, row, state)
        return {
            **payload_for_state(state),
            "message": f"Claimed {reward} {CURRENCY_NAME} daily reward"
                       + (" (2× ChatApp+ bonus)!" if plus_active else "."),
        }


def equip_item(db: Session, user_id: str, slot: str, item_id: str = "") -> dict[str, Any]:
    slot = str(slot or "").strip()
    if slot not in EQUIP_SLOTS:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Unknown equipment slot")
    item_id = str(item_id or "").strip()
    with _STORE_LOCK:
        state, row = _load_state(db, user_id, create=True)
        if not item_id:
            state["equipped"][slot] = ""
            _save_state(db, row, state)
            return {**payload_for_state(state), "message": "Cosmetic removed."}
        item = ITEM_BY_ID.get(item_id)
        if item is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Shop item not found")
        if item.get("slot") != slot:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="That item cannot go in this slot")
        if not _owns(state, item):
            detail = (
                "ChatApp+ is required to equip this Vault item"
                if item.get("plus_only")
                else "Purchase this item before equipping it"
            )
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=detail)
        state["equipped"][slot] = item_id
        _save_state(db, row, state)
        return {**payload_for_state(state), "message": f"Equipped {item['name']}."}


def _public_cosmetics_from_row(row: models.AppSetting | None) -> dict[str, Any]:
    if row is None:
        return {"plus": False, "frame": "", "accessory": ""}
    state = _normalize_state(_load_json(row))
    return {
        "plus": _plus_active(state),
        "frame": state["equipped"].get("animated_pic", ""),
        "accessory": state["equipped"].get("accessory", ""),
    }


def public_cosmetics(db: Session, user_id: str) -> dict[str, Any]:
    """Publicly visible equipped cosmetics used by profile/message payloads."""
    row = db.query(models.AppSetting).filter(
        models.AppSetting.key == setting_key(user_id)
    ).first()
    return _public_cosmetics_from_row(row)


def public_cosmetics_map(db: Session, user_ids) -> dict[str, dict[str, Any]]:
    """Batch variant of :func:`public_cosmetics` for member lists."""
    ids = {str(uid) for uid in (user_ids or []) if uid}
    if not ids:
        return {}
    result = {uid: {"plus": False, "frame": "", "accessory": ""} for uid in ids}
    keys = {setting_key(uid): uid for uid in ids}
    key_list = list(keys)
    for start in range(0, len(key_list), 200):
        chunk = key_list[start:start + 200]
        rows = db.query(models.AppSetting).filter(models.AppSetting.key.in_(chunk)).all()
        for row in rows:
            uid = keys.get(row.key)
            if uid:
                result[uid] = _public_cosmetics_from_row(row)
    return result


def export_for_user(db: Session, user_id: str) -> dict[str, Any]:
    row = db.query(models.AppSetting).filter(
        models.AppSetting.key == setting_key(user_id)
    ).first()
    if row is None:
        return {
            "coins": STARTING_COINS,
            "owned": [],
            "equipped": _fresh_state()["equipped"],
            "plus_active": False,
            "plus_expires_at": "",
            "gifts_sent": [],
            "gifts_received": [],
        }
    state = _normalize_state(_load_json(row))
    return {
        "coins": int(state["coins"]),
        "owned": list(state["owned"]),
        "equipped": dict(state["equipped"]),
        "plus_active": _plus_active(state),
        "plus_expires_at": state["plus_until"],
        "gifts_sent": list(state.get("gifts_sent") or []),
        "gifts_received": list(state.get("gifts_received") or []),
    }


async def gift_item(
    db: Session,
    giver: models.User,
    item_id: str,
    recipient_id: str,
    message: str = "",
) -> dict[str, Any]:
    """Send a paid shop item or ChatApp+ membership to another account.

    The server deducts the giver's Coins and credits the recipient in one
    database commit.  Gift prices use the giver's ChatApp+ discount, while the
    recipient never needs to be online or own anything beforehand.
    """
    item_id = str(item_id or "").strip()
    recipient_id = str(recipient_id or "").strip()
    note = _clean_gift_note(message)
    gift_plus = item_id == "plus"
    item = None if gift_plus else ITEM_BY_ID.get(item_id)
    if not gift_plus:
        if item is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Shop item not found")
        if item.get("plus_only"):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="ChatApp+ Vault items cannot be gifted",
            )
        if item["price"] <= 0:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Free items cannot be gifted",
            )
    if not recipient_id:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Choose someone to gift")
    if recipient_id == giver.id:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="You cannot gift yourself")

    recipient = db.query(models.User).filter(models.User.id == recipient_id).first()
    if recipient is None or recipient.deactivated:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Recipient not found")
    blocked = db.query(models.Block).filter(
        models.Block.user_id.in_((giver.id, recipient.id)),
        models.Block.blocked_user_id.in_((giver.id, recipient.id)),
    ).first()
    if blocked is not None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Gifting is unavailable for this user",
        )

    with _STORE_LOCK:
        giver_state, giver_row = _load_state(db, giver.id, create=True)
        recipient_state, recipient_row = _load_state(db, recipient.id, create=True)
        plus_active = _plus_active(giver_state)
        if gift_plus:
            cost = _price_with_discount({"price": PLUS_PRICE}, plus_active)
            gift_name = f"ChatApp+ ({PLUS_DURATION_DAYS} days)"
            notification_title = "You received ChatApp+!"
            notification_body = (
                f"{giver.username} gifted you {PLUS_DURATION_DAYS} days of ChatApp+!"
                + (f' Message: "{note}"' if note else "")
            )
            notification_kind = "plus"
            gift_tab = "plus_vault"
        else:
            assert item is not None
            if item_id in set(recipient_state.get("owned") or []):
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=f"{recipient.username} already owns {item['name']}",
                )
            cost = _price_with_discount(item, plus_active)
            gift_name = item["name"]
            notification_title = "You received a gift!"
            notification_body = (
                f"{giver.username} gifted you {item['name']}!"
                + (f' Message: "{note}"' if note else "")
            )
            notification_kind = item["kind"]
            gift_tab = item["tab"]
        if giver_state["coins"] < cost:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Not enough {CURRENCY_NAME}: this gift costs {cost}, you have {giver_state['coins']}",
            )
        if giver_row is None or recipient_row is None:
            raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Shop state unavailable")

        now = _now()
        at = _iso(now)
        giver_state["coins"] = int(giver_state["coins"]) - cost
        giver_state["gifts_sent"] = (
            list(giver_state.get("gifts_sent") or [])
            + [{
                "item_id": item_id,
                "item_name": gift_name,
                "other_id": recipient.id,
                "other_username": recipient.username,
                "cost": cost,
                "at": at,
            }]
        )[-20:]

        if gift_plus:
            old_until = _parse_dt(recipient_state.get("plus_until"))
            base = old_until if old_until and old_until > now else now
            recipient_state["plus_until"] = _iso(base + timedelta(days=PLUS_DURATION_DAYS))
        else:
            assert item is not None
            recipient_state["owned"] = sorted(
                set(recipient_state.get("owned") or []) | {item_id}
            )
        recipient_state["gifts_received"] = (
            list(recipient_state.get("gifts_received") or [])
            + [{
                "item_id": item_id,
                "item_name": gift_name,
                "other_id": giver.id,
                "other_username": giver.username,
                "message": note,
                "at": at,
            }]
        )[-20:]

        _write_state(giver_row, giver_state)
        _write_state(recipient_row, recipient_state)
        try:
            db.commit()
        except Exception:
            db.rollback()
            raise

        gift_payload = {
            "item_id": item_id,
            "item_name": gift_name,
            "recipient_id": recipient.id,
            "recipient_username": recipient.username,
            "cost": cost,
            "message": note,
        }
        result = {
            **payload_for_state(giver_state),
            "message": (
                f"Gifted {gift_name} to {recipient.username} for {cost} {CURRENCY_NAME}."
                + (
                    f" (ChatApp+ {PLUS_DISCOUNT_PERCENT}% discount applied)"
                    if plus_active and cost < (PLUS_PRICE if gift_plus else int(item["price"]))
                    else ""
                )
            ),
            "gift": gift_payload,
        }

    from .ws_handlers import notify_user

    await notify_user(
        db,
        recipient.id,
        "gift",
        notification_title,
        notification_body,
        data={
            "gift": True,
            "item_id": item_id,
            "item_name": gift_name,
            "gift_kind": notification_kind,
            "gift_tab": gift_tab,
            "from_user_id": giver.id,
            "from_username": giver.username,
            "message": note,
        },
    )
    return result
