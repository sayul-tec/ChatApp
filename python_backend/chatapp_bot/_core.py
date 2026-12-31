"""Runtime for the ChatApp bot library.

A bot script is executed once for every chat message. The script registers
handlers with ``listen``; when a handler matches, the helpers below collect
actions (``say``, ``reply``, ...) and the chat server applies them.
"""
from __future__ import annotations

import asyncio
import inspect
import random as _random
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable

MAX_ACTIONS = 12
MAX_TEXT = 2000


class BotError(Exception):
    """A clear error a bot author can fix."""


@dataclass
class Context:
    """Everything a bot handler needs to know about the current message."""

    message: dict[str, Any] = field(default_factory=dict)
    author: dict[str, Any] = field(default_factory=dict)
    channel: dict[str, Any] = field(default_factory=dict)
    server: dict[str, Any] = field(default_factory=dict)
    bot: dict[str, Any] = field(default_factory=dict)
    content: str = ""
    args: list[str] = field(default_factory=list)
    command: str = ""
    match: re.Match | None = None
    now: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    @classmethod
    def from_payload(cls, payload: dict[str, Any]) -> "Context":
        return cls(
            message=dict(payload.get("message") or {}),
            author=dict(payload.get("author") or {}),
            channel=dict(payload.get("channel") or {}),
            server=dict(payload.get("server") or {}),
            bot=dict(payload.get("bot") or {}),
            content=str(payload.get("content") or ""),
            args=list(payload.get("args") or []),
            command=str(payload.get("command") or ""),
        )

    @property
    def author_name(self) -> str:
        return str(self.author.get("name") or self.author.get("username") or "")

    @property
    def author_username(self) -> str:
        return str(self.author.get("username") or self.author_name)

    @property
    def channel_name(self) -> str:
        return str(self.channel.get("name") or "")

    @property
    def server_name(self) -> str:
        return str(self.server.get("name") or "")

    @property
    def bot_name(self) -> str:
        return str(self.bot.get("name") or "Bot")

    @property
    def words(self) -> list[str]:
        return self.content.split()

    def say(self, text: Any, *, channel: str | None = None) -> None:
        say(text, channel=channel)

    def reply(self, text: Any) -> None:
        reply(text)

    def send(self, channel: str, text: Any = None) -> None:
        send(channel, text)

    def mention(self, user: Any, text: Any = "") -> None:
        mention(user, text)

    def react(self, emoji: str) -> None:
        react(emoji)

    def delete_message(self, message: Any = None) -> None:
        delete_message(message)

    def purge_messages(self, count: int = 20) -> None:
        purge_messages(count)

    def mute_user(self, user: Any, minutes: int = 10, reason: str = "") -> None:
        mute_user(user, minutes=minutes, reason=reason)

    def unmute_user(self, user: Any) -> None:
        unmute_user(user)

    def kick_user(self, user: Any, reason: str = "") -> None:
        kick_user(user, reason=reason)

    def ban_user(self, user: Any, reason: str = "") -> None:
        ban_user(user, reason=reason)

    def unban_user(self, user: Any) -> None:
        unban_user(user)


@dataclass
class Trigger:
    """A registered message trigger. Returned by ``listen.keyword(...)`` etc."""

    kind: str
    value: str = ""
    options: dict[str, Any] = field(default_factory=dict)
    handler: Callable[..., Any] | None = None
    response: str | None = None
    _registered: bool = False

    @property
    def label(self) -> str:
        """Human-readable trigger name for the test console/log viewer."""
        if self.kind == "command":
            prefix = str(self.options.get("prefix") or "!")
            return f"command {prefix}{self.value}"
        if self.kind == "event":
            return f"event {self.value or 'message'}"
        if self.kind == "any":
            return "any message"
        if self.value:
            return f"{self.kind} {self.value!r}"
        return self.kind

    def __call__(self, handler: Callable[..., Any]) -> Callable[..., Any]:
        if not callable(handler):
            raise BotError("The decorated value must be a function")
        self.handler = handler
        _register(self)
        return handler

    def matches(self, ctx: Context) -> bool:
        content = ctx.content or ""
        if self.kind == "any":
            return True
        if self.kind == "event":
            return self.value in ("message", "message_new", "")
        if self.kind == "keyword":
            word = self.value
            if not word:
                raise BotError("listen.keyword() needs a non-empty word; use listen.any() for every message")
            case_sensitive = bool(self.options.get("case_sensitive"))
            exact = bool(self.options.get("exact"))
            haystack = content if case_sensitive else content.lower()
            needle = word if case_sensitive else word.lower()
            if exact:
                return haystack.strip() == needle
            flags = 0 if case_sensitive else re.IGNORECASE
            return re.search(r"(?<!\w)" + re.escape(word) + r"(?!\w)", content, flags) is not None
        if self.kind == "contains":
            if self.options.get("case_sensitive"):
                return self.value in content
            return self.value.lower() in content.lower()
        if self.kind == "startswith":
            if self.options.get("case_sensitive"):
                return content.lstrip().startswith(self.value)
            return content.lstrip().lower().startswith(self.value.lower())
        if self.kind == "endswith":
            if self.options.get("case_sensitive"):
                return content.rstrip().endswith(self.value)
            return content.rstrip().lower().endswith(self.value.lower())
        if self.kind == "equals":
            if self.options.get("case_sensitive"):
                return content.strip() == self.value
            return content.strip().lower() == self.value.lower()
        if self.kind == "regex":
            flags = self.options.get("flags", 0)
            try:
                match = re.search(self.value, content, flags)
            except re.error as exc:
                raise BotError(f"Invalid regex: {exc}") from exc
            if match:
                ctx.match = match
                ctx.args = list(match.groups())
                return True
            return False
        if self.kind == "command":
            text = content.lstrip()
            names = [self.value] + list(self.options.get("aliases") or [])
            prefix = str(self.options.get("prefix") or "!")
            for name in names:
                head = prefix + name
                if not text[:len(head)].lower() == head.lower():
                    continue
                rest = text[len(head):]
                if rest and not rest[0].isspace():
                    continue
                ctx.command = name
                ctx.args = rest.split()
                return True
            return False
        return False


# ---------------------------------------------------------------------------
# Registry and action collection
# ---------------------------------------------------------------------------

_handlers: list[Trigger] = []
_actions: list[dict[str, Any]] = []
_errors: list[str] = []
_matched: list[str] = []
_context: Context | None = None
_in_handler = False


def reset() -> None:
    """Clear state before a new script execution."""
    global _context, _in_handler
    _handlers.clear()
    _actions.clear()
    _errors.clear()
    _matched.clear()
    _context = None
    _in_handler = False


def _register(trigger: Trigger) -> None:
    if not trigger._registered:
        _handlers.append(trigger)
        trigger._registered = True


def _add_action(action: dict[str, Any]) -> None:
    if len(_actions) >= MAX_ACTIONS:
        _errors.append(f"Too many actions (max {MAX_ACTIONS}); extra actions were ignored")
        return
    _actions.append(action)


def _require_context() -> Context:
    if _context is None:
        raise BotError("say()/reply() can only be used inside a bot handler")
    return _context


def _as_text(value: Any) -> str:
    text = str(value if value is not None else "")
    if len(text) > MAX_TEXT:
        text = text[:MAX_TEXT]
    return text


# ---------------------------------------------------------------------------
# Public action helpers
# ---------------------------------------------------------------------------

def say(text: Any, *, channel: str | None = None) -> None:
    """Send text to the current channel (or the channel named in ``channel``)."""
    _require_context()
    action: dict[str, Any] = {"type": "say", "text": _as_text(text)}
    if channel:
        action["channel"] = str(channel)
    _add_action(action)


def reply(text: Any) -> None:
    """Send text as a reply to the message that triggered the bot."""
    _require_context()
    _add_action({"type": "reply", "text": _as_text(text)})


def send(channel: str, text: Any = None) -> None:
    """Send text to a specific channel (ID or name)."""
    _require_context()
    if text is None:
        text = channel
        channel = ""
    action: dict[str, Any] = {"type": "say", "text": _as_text(text)}
    if channel:
        action["channel"] = str(channel)
    _add_action(action)


def mention(user: Any, text: Any = "") -> None:
    """Mention a user, optionally followed by text."""
    _require_context()
    if isinstance(user, dict):
        name = str(user.get("username") or user.get("name") or "")
    else:
        name = str(user or "")
    name = name.lstrip("@")
    body = _as_text(text).strip()
    prefix = f"@{name}" if name else ""
    _add_action({"type": "say", "text": (prefix + (" " + body if body else "")).strip()})


def react(emoji: str) -> None:
    """Add an emoji reaction to the triggering message."""
    _require_context()
    _add_action({"type": "react", "emoji": _as_text(emoji)[:32]})


def _user_ref(user: Any) -> str:
    """Turn a context user/dict/username into the string the server resolves."""
    if isinstance(user, dict):
        value = user.get("id") or user.get("username") or user.get("name")
    else:
        value = user
    ref = str(value or "").strip().lstrip("@")
    if not ref:
        raise BotError("A user is required (try ctx.author)")
    if len(ref) > 64:
        raise BotError("That user reference is too long")
    return ref


def _message_ref(message: Any) -> str:
    """Turn a message dict/id into a message reference ('' means the trigger)."""
    if message is None:
        return ""
    if isinstance(message, dict):
        value = message.get("id")
    else:
        value = message
    ref = str(value or "").strip()
    if len(ref) > 64:
        raise BotError("That message reference is too long")
    return ref


def _minutes(value: Any) -> int:
    try:
        minutes = int(value)
    except (TypeError, ValueError) as exc:
        raise BotError("minutes must be a whole number") from exc
    return max(1, min(minutes, 7 * 24 * 60))


def _reason(value: Any) -> str:
    return _as_text(value).strip()[:200]


def delete_message(message: Any = None) -> None:
    """Delete the triggering message, or a message dict/id supplied by the bot."""
    _require_context()
    _add_action({"type": "delete_message", "message_id": _message_ref(message)})


def purge_messages(count: int = 20) -> None:
    """Delete the most recent messages in the triggering channel (max 100)."""
    _require_context()
    try:
        amount = int(count)
    except (TypeError, ValueError) as exc:
        raise BotError("purge_messages(count) needs a whole number") from exc
    _add_action({"type": "purge", "count": max(1, min(amount, 100))})


def mute_user(user: Any, minutes: int = 10, reason: str = "") -> None:
    """Temporarily stop a member from sending or editing messages."""
    _require_context()
    _add_action({
        "type": "mute",
        "user": _user_ref(user),
        "minutes": _minutes(minutes),
        "reason": _reason(reason),
    })


def unmute_user(user: Any) -> None:
    """Remove a member's active mute."""
    _require_context()
    _add_action({"type": "unmute", "user": _user_ref(user)})


def kick_user(user: Any, reason: str = "") -> None:
    """Remove a member from the server. They can rejoin with an invite."""
    _require_context()
    _add_action({"type": "kick", "user": _user_ref(user), "reason": _reason(reason)})


def ban_user(user: Any, reason: str = "") -> None:
    """Ban a member from the server and remove them from it."""
    _require_context()
    _add_action({"type": "ban", "user": _user_ref(user), "reason": _reason(reason)})


def unban_user(user: Any) -> None:
    """Lift a server ban (the user is not automatically re-added)."""
    _require_context()
    _add_action({"type": "unban", "user": _user_ref(user)})


def log(message: Any) -> None:
    """Write a line to the bot's diagnostic log (stderr)."""
    _require_context()
    _add_action({"type": "log", "text": _as_text(message)})


def now() -> datetime:
    """Current UTC time. Use it with ``ctx.now`` for per-message timestamps."""
    return datetime.now(timezone.utc)


def random_int(low: int, high: int) -> int:
    """Random integer between ``low`` and ``high`` (inclusive)."""
    return _random.randint(int(low), int(high))


def random_choice(items: Any) -> Any:
    """Pick one item from a non-empty list/tuple."""
    sequence = list(items)
    if not sequence:
        raise BotError("random_choice() needs at least one item")
    return _random.choice(sequence)


# ---------------------------------------------------------------------------
# Handler dispatch
# ---------------------------------------------------------------------------

def _call_handler(trigger: Trigger, ctx: Context) -> Any:
    if trigger.response is not None:
        say(trigger.response)
    handler = trigger.handler
    if handler is None:
        return None
    try:
        sig = inspect.signature(handler)
        positional = [
            p for p in sig.parameters.values()
            if p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD)
        ]
        args = (ctx,) if positional else ()
    except (TypeError, ValueError):
        args = (ctx,)
    if inspect.iscoroutinefunction(handler):
        return asyncio.run(handler(*args))
    return handler(*args)


def dispatch(ctx: Context) -> list[dict[str, Any]]:
    """Run every matching handler and return the collected actions."""
    global _context, _in_handler
    _context = ctx
    for trigger in list(_handlers):
        try:
            if not trigger.matches(ctx):
                continue
            _matched.append(trigger.label)
            _in_handler = True
            result = _call_handler(trigger, ctx)
            _in_handler = False
            if isinstance(result, str) and result.strip():
                say(result)
        except BotError as exc:
            _errors.append(str(exc))
        except Exception as exc:  # noqa: BLE001 - report script errors to the owner
            _errors.append(f"{type(exc).__name__}: {exc}")
        finally:
            _in_handler = False
    return list(_actions)


def errors() -> list[str]:
    return list(_errors)


def matched() -> list[str]:
    """Return the trigger labels that matched (used by the test console)."""
    return list(_matched)


# ---------------------------------------------------------------------------
# The ``listen`` object
# ---------------------------------------------------------------------------

class _Listen:
    def _make(self, kind: str, value: str = "", *, response: str | None = None,
              **options: Any) -> Trigger:
        trigger = Trigger(kind=kind, value=value, options=options, response=response)
        if response is not None:
            _register(trigger)
        return trigger

    def keyword(self, word: str, *, exact: bool = False, case_sensitive: bool = False,
                response: str | None = None) -> Trigger:
        """Match a word/phrase when it appears as a whole word.

        Use as a decorator, or pass ``response="..."`` for a one-line bot.
        """
        if not str(word or "").strip():
            raise BotError("listen.keyword() needs a non-empty word; use listen.any() for every message")
        return self._make("keyword", str(word), response=response,
                          exact=exact, case_sensitive=case_sensitive)

    def contains(self, text: str, *, case_sensitive: bool = False,
                 response: str | None = None) -> Trigger:
        """Match when the message contains this text anywhere."""
        if not str(text or ""):
            raise BotError("listen.contains() needs non-empty text")
        return self._make("contains", str(text), response=response,
                          case_sensitive=case_sensitive)

    def startswith(self, text: str, *, case_sensitive: bool = False,
                   response: str | None = None) -> Trigger:
        return self._make("startswith", str(text), response=response,
                          case_sensitive=case_sensitive)

    def endswith(self, text: str, *, case_sensitive: bool = False,
                 response: str | None = None) -> Trigger:
        return self._make("endswith", str(text), response=response,
                          case_sensitive=case_sensitive)

    def equals(self, text: str, *, case_sensitive: bool = False,
               response: str | None = None) -> Trigger:
        return self._make("equals", str(text), response=response,
                          case_sensitive=case_sensitive)

    def regex(self, pattern: str, *, flags: int = 0,
              response: str | None = None) -> Trigger:
        """Match a Python regular expression. Capture groups become ctx.args."""
        try:
            re.compile(pattern, flags)
        except re.error as exc:
            raise BotError(f"Invalid regex: {exc}") from exc
        return self._make("regex", str(pattern), response=response, flags=flags)

    def command(self, name: str, *, prefix: str = "!", aliases: list[str] | None = None,
                response: str | None = None) -> Trigger:
        """Match ``!name`` (or another prefix). The rest becomes ctx.args."""
        clean = str(name or "").strip()
        if not clean:
            raise BotError("listen.command() needs a command name")
        return self._make("command", clean, response=response,
                          prefix=prefix or "!", aliases=list(aliases or []))

    def any(self, *, response: str | None = None) -> Trigger:
        """Match every message. Use sparingly."""
        return self._make("any", response=response)

    def event(self, name: str = "message", *, response: str | None = None) -> Trigger:
        """Reserved for future event types; currently supports message events."""
        return self._make("event", str(name or "message"), response=response)

    # Friendly alias
    def on_message(self, *, response: str | None = None) -> Trigger:
        return self.any(response=response)


listen = _Listen()

__all__ = [
    "BotError",
    "Context",
    "MAX_ACTIONS",
    "MAX_TEXT",
    "Trigger",
    "ban_user",
    "delete_message",
    "dispatch",
    "errors",
    "kick_user",
    "listen",
    "log",
    "matched",
    "mention",
    "mute_user",
    "now",
    "purge_messages",
    "random_choice",
    "random_int",
    "react",
    "reply",
    "reset",
    "say",
    "send",
    "unban_user",
    "unmute_user",
]
