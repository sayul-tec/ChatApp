"""Small, predictable moderation helpers.

These are deliberately simple rules: slow mode, blocked words, link blocking,
mention limits and a short spam window.  They are enforced in both the REST and
WebSocket send paths so a client cannot bypass them by switching transports.
"""
from __future__ import annotations

import json
import math
import re
import threading
import time
from datetime import datetime, timezone

from sqlalchemy.orm import Session

from . import models
from .permissions import is_superadmin

DEFAULT_AUTOMOD = {
    "enabled": False,
    "blocked_words": [],
    "block_links": False,
    "max_mentions": 0,
    "spam_limit": 0,
    "spam_window_seconds": 10,
}
MAX_BLOCKED_WORDS = 100
MAX_WORD_LENGTH = 64
MAX_MENTIONS = 50
MAX_SPAM_LIMIT = 60
MAX_SPAM_WINDOW = 300
_URL_RE = re.compile(r"https?://|www\.", re.IGNORECASE)
_SPAM_LOCK = threading.Lock()
_SPAM_RECENT: dict[tuple[str, str], list[float]] = {}


def sanitize(raw) -> dict:
    if not isinstance(raw, dict):
        raw = {}
    words: list[str] = []
    seen: set[str] = set()
    for item in (raw.get("blocked_words") or [])[:MAX_BLOCKED_WORDS * 2]:
        word = str(item or "").strip()[:MAX_WORD_LENGTH]
        if not word:
            continue
        key = word.lower()
        if key in seen:
            continue
        seen.add(key)
        words.append(word)
        if len(words) >= MAX_BLOCKED_WORDS:
            break
    try:
        max_mentions = max(0, min(int(raw.get("max_mentions") or 0), MAX_MENTIONS))
    except (TypeError, ValueError):
        max_mentions = 0
    try:
        spam_limit = max(0, min(int(raw.get("spam_limit") or 0), MAX_SPAM_LIMIT))
    except (TypeError, ValueError):
        spam_limit = 0
    try:
        spam_window = max(1, min(int(raw.get("spam_window_seconds") or 10), MAX_SPAM_WINDOW))
    except (TypeError, ValueError):
        spam_window = 10
    return {
        "enabled": bool(raw.get("enabled")),
        "blocked_words": words,
        "block_links": bool(raw.get("block_links")),
        "max_mentions": max_mentions,
        "spam_limit": spam_limit,
        "spam_window_seconds": spam_window,
    }


def parse(server: models.Server | None) -> dict:
    if not server:
        return dict(DEFAULT_AUTOMOD)
    try:
        raw = json.loads(getattr(server, "automod", "") or "{}")
    except (TypeError, ValueError):
        raw = {}
    return sanitize(raw)


def check_message(
    db: Session,
    server: models.Server | None,
    channel: models.Channel,
    user: models.User,
    content: str,
) -> tuple[bool, str]:
    """Return (allowed, detail).  Blocked messages are not stored."""
    rules = parse(server)
    if not rules.get("enabled"):
        return True, ""
    text = content or ""
    lowered = text.lower()
    for word in rules.get("blocked_words") or []:
        if word.lower() in lowered:
            return False, f"Auto-mod blocked a word on this server: {word}"
    if rules.get("block_links") and _URL_RE.search(text):
        return False, "Links are not allowed in this server's channels"
    max_mentions = int(rules.get("max_mentions") or 0)
    if max_mentions and text.count("@") > max_mentions:
        return False, f"Too many mentions (max {max_mentions})"
    limit = int(rules.get("spam_limit") or 0)
    if limit:
        window = int(rules.get("spam_window_seconds") or 10)
        now = time.monotonic()
        key = (user.id, channel.id)
        with _SPAM_LOCK:
            recent = [t for t in _SPAM_RECENT.get(key, []) if now - t <= window]
            if len(recent) >= limit:
                _SPAM_RECENT[key] = recent
                return False, f"Slow down — auto-mod allows {limit} messages per {window}s"
            recent.append(now)
            _SPAM_RECENT[key] = recent
            if len(_SPAM_RECENT) > 5000:
                # Drop stale keys rather than growing forever on a busy server.
                for k, values in list(_SPAM_RECENT.items()):
                    if not values or now - values[-1] > 600:
                        _SPAM_RECENT.pop(k, None)
    return True, ""


def slowmode_remaining(
    db: Session,
    channel: models.Channel,
    user: models.User,
    member: models.ServerMember | None,
) -> int:
    """Seconds left before this user may post again (0 means allowed)."""
    seconds = int(getattr(channel, "slowmode_seconds", 0) or 0)
    if seconds <= 0:
        return 0
    if is_superadmin(user) or (member and member.role in {"owner", "admin"}):
        return 0
    last = db.query(models.Message).filter(
        models.Message.channel_id == channel.id,
        models.Message.author_id == user.id,
    ).order_by(models.Message.created_at.desc()).first()
    if not last or not last.created_at:
        return 0
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    elapsed = (now - last.created_at).total_seconds()
    if elapsed >= seconds:
        return 0
    return max(1, math.ceil(seconds - elapsed))
