"""Trusted safety filter for server bots.

This is a drop-in ChatApp module. Edit the word lists and switches below to
match your community. It runs in the main server process, before bot output is
stored or broadcast, and it cannot be changed by a server owner from the web UI.

Module contract used by ``app/bot_engine.py``:

    filter_incoming(context) -> bool | (bool, reason)
    filter_outgoing(text, context) -> str | None | (str | None, reason)
    filter_action(action, context) -> dict | None

Return ``None``/``False`` to drop an action. Returning a string/dict lets it
through (possibly modified).
"""
from __future__ import annotations

import re

MODULE_KEY = "chatapp-module-key"

MAX_INCOMING_LENGTH = 4_000
MAX_OUTGOING_LENGTH = 2_000
MAX_ACTIONS_PER_TRIGGER = 8

# Add or remove words for your community. Matching is whole-word and
# case-insensitive; matched outgoing words are replaced with ***.
BLOCKED_WORDS = {
    "nigger",
    "faggot",
    "retard",
    "kys",
}

# Block common chat-invite spam by default. Set to an empty tuple to allow.
BLOCKED_LINK_PATTERNS = (
    r"discord(?:\.gg|\.com/invite)/[A-Za-z0-9_-]+",
    r"discordapp\.com/invite/[A-Za-z0-9_-]+",
)

# Set False if bots should never be allowed to post links.
ALLOW_LINKS = True
# Set False to strip @everyone and @here from bot output.
ALLOW_MASS_MENTIONS = False

_URL_RE = re.compile(r"(?:https?://|www\.)\S+", re.IGNORECASE)
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_ACTION_TYPES = {
    "say", "reply", "send", "mention", "react", "log",
    # Moderation actions are still explicit, typed actions. The bot engine
    # performs the real permission and target checks after this filter.
    "delete_message", "purge",
    "mute", "unmute", "kick", "ban", "unban",
}
_MOD_ACTIONS = {"mute", "unmute", "kick", "ban", "unban"}
MAX_MUTE_MINUTES = 7 * 24 * 60
MAX_PURGE = 100


def _text(value: object) -> str:
    return str(value if value is not None else "")


def _clean(text: object) -> str:
    value = _text(text)
    value = _CONTROL_RE.sub("", value)
    value = value.replace("\r\n", "\n").replace("\r", "\n")
    value = re.sub(r"[ \t]{3,}", "  ", value)
    value = re.sub(r"\n{4,}", "\n\n\n", value)
    return value.strip()


def _has_blocked_word(text: str) -> bool:
    folded = text.casefold()
    for word in BLOCKED_WORDS:
        if not word:
            continue
        if re.search(r"(?<!\w)" + re.escape(word.casefold()) + r"(?!\w)", folded):
            return True
    return False


def filter_incoming(context: dict) -> tuple[bool, str]:
    """Reject oversized messages before a bot process is started."""
    content = _text(context.get("content"))
    if len(content) > MAX_INCOMING_LENGTH:
        return False, "message is too long for bots"
    return True, ""


def filter_outgoing(text: object, context: dict) -> str | None:
    """Clean, mask, and length-limit text produced by a bot."""
    value = _clean(text)
    if not value:
        return None
    if len(value) > MAX_OUTGOING_LENGTH:
        value = value[:MAX_OUTGOING_LENGTH].rstrip()
    if _has_blocked_word(value):
        for word in BLOCKED_WORDS:
            if not word:
                continue
            value = re.sub(
                r"(?<!\w)" + re.escape(word) + r"(?!\w)",
                "***",
                value,
                flags=re.IGNORECASE,
            )
    for pattern in BLOCKED_LINK_PATTERNS:
        value = re.sub(pattern, "[invite removed]", value, flags=re.IGNORECASE)
    if not ALLOW_MASS_MENTIONS:
        value = re.sub(r"@everyone", "@ everyone", value, flags=re.IGNORECASE)
        value = re.sub(r"@here", "@ here", value, flags=re.IGNORECASE)
    if not ALLOW_LINKS:
        value = _URL_RE.sub("[link removed]", value)
    value = value.strip()
    return value or None


def _ref(value: object) -> str:
    ref = _clean(value).lstrip("@").strip()
    if not ref or len(ref) > 64:
        return ""
    return ref


def filter_action(action: dict, context: dict) -> dict | None:
    """Validate the shape of an action before the server applies it."""
    if not isinstance(action, dict):
        return None
    kind = _text(action.get("type")).lower()
    if kind not in _ACTION_TYPES:
        return None

    if kind == "react":
        emoji = _text(action.get("emoji")).strip()
        if not emoji:
            return None
        action["emoji"] = emoji[:32]
        return action

    if kind in {"delete_message"}:
        message_id = _text(action.get("message_id")).strip()
        if len(message_id) > 64:
            return None
        action["message_id"] = message_id
        return action

    if kind == "purge":
        try:
            count = int(action.get("count") or 1)
        except (TypeError, ValueError):
            return None
        action["count"] = max(1, min(count, MAX_PURGE))
        return action

    if kind in _MOD_ACTIONS:
        user = _ref(action.get("user"))
        if not user:
            return None
        action["user"] = user
        action["reason"] = _clean(action.get("reason"))[:200]
        if kind == "mute":
            try:
                minutes = int(action.get("minutes") or 10)
            except (TypeError, ValueError):
                return None
            action["minutes"] = max(1, min(minutes, MAX_MUTE_MINUTES))
        return action

    # Chat and diagnostic actions need non-empty text.
    text = _text(action.get("text"))
    if not text.strip():
        return None
    action["text"] = text[:MAX_OUTGOING_LENGTH]
    channel = action.get("channel")
    if channel is not None:
        channel = _text(channel).strip()
        if len(channel) > 128:
            return None
        action["channel"] = channel
    return action


def setup(app) -> None:
    """Modules may expose setup(app); this filter has nothing to register."""
    return None
