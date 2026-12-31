"""Small, dependency-free safety helpers for bot authors.

The server also runs the trusted drop-in module in
``python_backend/modules/safety_filter.py`` on every outgoing bot message.
These helpers are for extra checks inside a bot script.

This module deliberately imports nothing. Bot scripts may access
``chatapp_bot.filters``, so keeping it free of interpreter-level modules makes
the restricted bot environment much harder to escape.
"""
from __future__ import annotations

MAX_MESSAGE_LENGTH = 2000

# A conservative default. Server owners can add their own words in the
# drop-in safety module without changing this library.
DEFAULT_BLOCKED_WORDS = {
    "nigger",
    "faggot",
    "retard",
    "kys",
}

_CONTROL_TABLE = {
    **{code: None for code in range(0x00, 0x09)},
    0x0B: None,
    0x0C: None,
    **{code: None for code in range(0x0E, 0x20)},
    0x7F: None,
}


def _is_word_char(char: str) -> bool:
    return bool(char) and (char.isalnum() or char == "_")


def _word_hit(text: str, word: str) -> bool:
    folded = text.casefold()
    needle = word.casefold()
    start = 0
    while needle:
        index = folded.find(needle, start)
        if index < 0:
            return False
        before = folded[index - 1] if index else " "
        after_index = index + len(needle)
        after = folded[after_index] if after_index < len(folded) else " "
        if not _is_word_char(before) and not _is_word_char(after):
            return True
        start = index + 1
    return False


def _replace_word(text: str, word: str, replacement: str) -> str:
    folded = text.casefold()
    needle = word.casefold()
    if not needle:
        return text
    parts: list[str] = []
    start = 0
    while True:
        index = folded.find(needle, start)
        if index < 0:
            break
        before = folded[index - 1] if index else " "
        after_index = index + len(needle)
        after = folded[after_index] if after_index < len(folded) else " "
        if not _is_word_char(before) and not _is_word_char(after):
            parts.append(text[start:index])
            parts.append(replacement)
            start = after_index
        else:
            parts.append(text[start:index + 1])
            start = index + 1
    parts.append(text[start:])
    return "".join(parts)


def clean(text: object, *, max_length: int = MAX_MESSAGE_LENGTH) -> str:
    """Normalize whitespace and remove control characters."""
    value = str(text if text is not None else "")
    value = value.translate(_CONTROL_TABLE)
    value = value.replace("\r\n", "\n").replace("\r", "\n")
    while "   " in value:
        value = value.replace("   ", "  ")
    while "\n\n\n\n" in value:
        value = value.replace("\n\n\n\n", "\n\n\n")
    return value.strip()[:max_length]


def too_long(text: object, *, max_length: int = MAX_MESSAGE_LENGTH) -> bool:
    return len(str(text or "")) > max_length


def contains_blocked(text: object, words: set[str] | None = None) -> bool:
    value = str(text or "")
    blocked = DEFAULT_BLOCKED_WORDS if words is None else words
    return any(_word_hit(value, str(word)) for word in blocked if word)


def has_link(text: object) -> bool:
    for token in str(text or "").casefold().split():
        token = token.lstrip("(<[{\"'")
        if token.startswith(("http://", "https://", "www.")):
            return True
    return False


def no_links(text: object) -> bool:
    return not has_link(text)


def has_mass_mention(text: object) -> bool:
    value = str(text or "").casefold()
    return "@everyone" in value or "@here" in value


def safe(text: object, *, max_length: int = MAX_MESSAGE_LENGTH,
         words: set[str] | None = None, allow_links: bool = True) -> bool:
    """True when text is reasonable for a chat message."""
    original = str(text or "")
    value = clean(original, max_length=max_length)
    if not value or len(original) > max_length:
        return False
    if contains_blocked(value, words):
        return False
    if has_mass_mention(value):
        return False
    if not allow_links and has_link(value):
        return False
    return True


def sanitize(text: object, *, max_length: int = MAX_MESSAGE_LENGTH,
             words: set[str] | None = None, allow_links: bool = True) -> str:
    """Clean text, mask blocked words and remove mass mentions.

    Returns an empty string when the result should not be posted.
    """
    value = clean(text, max_length=max_length)
    if not value:
        return ""
    if not allow_links:
        kept = []
        for token in value.split():
            stripped = token.lstrip("(<[{\"'")
            kept.append("[link removed]" if stripped.startswith(("http://", "https://", "www.")) else token)
        value = " ".join(kept)
    blocked = DEFAULT_BLOCKED_WORDS if words is None else words
    for word in blocked:
        if word:
            value = _replace_word(value, str(word), "***")
    value = _replace_word(value, "@everyone", "@ everyone")
    value = _replace_word(value, "@here", "@ here")
    return value.strip()[:max_length]


__all__ = [
    "DEFAULT_BLOCKED_WORDS",
    "MAX_MESSAGE_LENGTH",
    "clean",
    "contains_blocked",
    "has_link",
    "has_mass_mention",
    "no_links",
    "safe",
    "sanitize",
    "too_long",
]
