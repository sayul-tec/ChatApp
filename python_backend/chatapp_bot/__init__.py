"""ChatApp bot library.

Example::

    from chatapp_bot import listen, say

    @listen.keyword("hello")
    def hello(ctx):
        say("example")

Server owners paste this code into a server's Bots panel. The chat server runs
it in a short-lived, restricted subprocess for each matching message.
"""
from . import filters
from ._core import (
    BotError,
    Context,
    MAX_ACTIONS,
    MAX_TEXT,
    Trigger,
    ban_user,
    delete_message,
    kick_user,
    listen,
    log,
    mention,
    mute_user,
    now,
    purge_messages,
    random_choice,
    random_int,
    react,
    reply,
    say,
    send,
    unban_user,
    unmute_user,
)

# Do not expose the runtime module itself to bot scripts. The public API above
# is all a script needs; hiding _core also keeps its imports out of reach.
import sys as _sys

_sys.modules[__name__].__dict__.pop("_core", None)
del _sys

__all__ = [
    "BotError",
    "Context",
    "MAX_ACTIONS",
    "MAX_TEXT",
    "Trigger",
    "ban_user",
    "delete_message",
    "filters",
    "kick_user",
    "listen",
    "log",
    "mention",
    "mute_user",
    "now",
    "purge_messages",
    "random_choice",
    "random_int",
    "react",
    "reply",
    "say",
    "send",
    "unban_user",
    "unmute_user",
]
