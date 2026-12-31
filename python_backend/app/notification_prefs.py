"""Notification preference helpers.

Preferences are stored as JSON on the user row so adding a new scope does not
need a schema change.  The effective rule for a message is, from most specific
to least specific:

    channel override -> server override -> global default

Direct messages default to "all" unless the user explicitly muted that DM or
set the global mode to "none".
"""
import json
import re
from datetime import datetime

from . import models

MODES = {"all", "mentions", "none"}
DEFAULT_PREFS = {
    "mode": "all",
    "keywords": [],
    "quiet_start": "",
    "quiet_end": "",
    "push": True,
    "servers": {},
    "channels": {},
    "dms": {},
}
_TIME_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
_MAX_KEYWORDS = 20
_MAX_KEYWORD_LEN = 32
_MAX_OVERRIDES = 250


def _clean_keywords(value) -> list[str]:
    if not isinstance(value, list):
        return []
    out: list[str] = []
    seen: set[str] = set()
    for item in value[:_MAX_KEYWORDS * 2]:
        keyword = str(item or "").strip()[:_MAX_KEYWORD_LEN]
        if not keyword:
            continue
        key = keyword.lower()
        if key in seen:
            continue
        seen.add(key)
        out.append(keyword)
        if len(out) >= _MAX_KEYWORDS:
            break
    return out


def _clean_time(value) -> str:
    text = str(value or "").strip()
    return text if _TIME_RE.match(text) else ""


def _clean_scope(value) -> dict | None:
    if not isinstance(value, dict):
        return None
    scope: dict = {}
    mode = str(value.get("mode") or "").strip().lower()
    if mode in MODES:
        scope["mode"] = mode
    keywords = _clean_keywords(value.get("keywords"))
    if keywords:
        scope["keywords"] = keywords
    return scope or None


def _clean_scope_map(value) -> dict:
    if not isinstance(value, dict):
        return {}
    out: dict = {}
    for key, raw in list(value.items())[:_MAX_OVERRIDES]:
        scope_id = str(key or "").strip()[:64]
        if not scope_id:
            continue
        clean = _clean_scope(raw)
        if clean:
            out[scope_id] = clean
    return out


def sanitize_prefs(raw) -> dict:
    """Return a safe, fully-populated preference dictionary."""
    if not isinstance(raw, dict):
        raw = {}
    prefs = {
        "mode": str(raw.get("mode") or "all").strip().lower(),
        "keywords": _clean_keywords(raw.get("keywords")),
        "quiet_start": _clean_time(raw.get("quiet_start")),
        "quiet_end": _clean_time(raw.get("quiet_end")),
        "push": bool(raw.get("push", True)),
        "servers": _clean_scope_map(raw.get("servers")),
        "channels": _clean_scope_map(raw.get("channels")),
        "dms": _clean_scope_map(raw.get("dms")),
    }
    if prefs["mode"] not in MODES:
        prefs["mode"] = "all"
    return prefs


def parse_prefs(user: models.User) -> dict:
    try:
        raw = json.loads(getattr(user, "notification_prefs", "") or "{}")
    except (TypeError, ValueError):
        raw = {}
    return sanitize_prefs(raw)


def prefs_json(prefs: dict) -> str:
    return json.dumps(sanitize_prefs(prefs), separators=(",", ":"))


def _dedupe_keywords(*groups: list[str]) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for group in groups:
        for keyword in group or []:
            key = keyword.lower()
            if key not in seen:
                seen.add(key)
                out.append(keyword)
    return out[:_MAX_KEYWORDS]


def effective_prefs(
    prefs: dict,
    *,
    server_id: str = "",
    channel_id: str = "",
    dm_id: str = "",
) -> dict:
    """Resolve the effective mode/keywords/push flag for one conversation."""
    mode = prefs.get("mode", "all")
    keywords = list(prefs.get("keywords") or [])
    source = "global"

    if dm_id:
        override = (prefs.get("dms") or {}).get(dm_id)
        if override:
            mode = override.get("mode", "all")
            keywords += override.get("keywords") or []
            source = "dm"
        else:
            # DMs are important: default to all unless the user explicitly
            # turned notifications off globally.
            mode = "none" if mode == "none" else "all"
    else:
        if server_id:
            override = (prefs.get("servers") or {}).get(server_id)
            if override:
                mode = override.get("mode", mode)
                keywords += override.get("keywords") or []
                source = "server"
        if channel_id:
            override = (prefs.get("channels") or {}).get(channel_id)
            if override:
                mode = override.get("mode", mode)
                keywords += override.get("keywords") or []
                source = "channel"

    return {
        "mode": mode if mode in MODES else "all",
        "keywords": _dedupe_keywords(keywords),
        "push": bool(prefs.get("push", True)),
        "source": source,
    }


def quiet_now(prefs: dict, now: datetime | None = None) -> bool:
    """True when the user's local quiet-hours window covers ``now``.

    ChatApp is normally self-hosted next to its users, so the server's local
    time is a reasonable default.  The browser still enforces the same window
    for in-app notifications.
    """
    start = _clean_time(prefs.get("quiet_start"))
    end = _clean_time(prefs.get("quiet_end"))
    if not start or not end or start == end:
        return False
    try:
        now = now or datetime.now()
        current = now.hour * 60 + now.minute
        sh, sm = (int(part) for part in start.split(":"))
        eh, em = (int(part) for part in end.split(":"))
        start_m, end_m = sh * 60 + sm, eh * 60 + em
        return start_m < end_m and start_m <= current < end_m or start_m > end_m and (current >= start_m or current < end_m)
    except (TypeError, ValueError):
        return False


def notification_decision(
    prefs: dict,
    content: str,
    mentioned: bool,
    *,
    server_id: str = "",
    channel_id: str = "",
    dm_id: str = "",
) -> tuple[bool, dict, str]:
    """Return (should_notify, effective_prefs, reason)."""
    effective = effective_prefs(
        prefs, server_id=server_id, channel_id=channel_id, dm_id=dm_id
    )
    if effective["mode"] == "none":
        return False, effective, ""
    text = (content or "").lower()
    keyword = next(
        (k for k in effective["keywords"] if k.lower() in text),
        "",
    )
    if mentioned:
        return True, effective, "mention"
    if keyword:
        return True, effective, "keyword"
    if effective["mode"] == "all":
        return True, effective, "message"
    return False, effective, ""
