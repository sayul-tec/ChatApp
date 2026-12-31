"""Subprocess entry point for one bot execution.

The parent process sends JSON on stdin::

    {"source": "...", "context": {...}}

and receives JSON on stdout::

    {"actions": [...], "errors": [...]}

Nothing in this module touches the database or the network. The parent applies
validated actions after the child exits.
"""
from __future__ import annotations

import json
import sys
import traceback

from chatapp_bot import _core as runtime
import chatapp_bot as _chatapp_package

# Importing _core for the runtime sets it as a package attribute. Remove it
# again so user code cannot reach the runtime module through chatapp_bot._core.
_chatapp_package.__dict__.pop("_core", None)
del _chatapp_package

from .bot_safety import SAFE_BUILTINS, validate_source


def _write(payload: dict) -> None:
    data = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    sys.stdout.buffer.write(data)
    sys.stdout.buffer.flush()


def _fail(message: str) -> None:
    _write({"actions": [], "errors": [message], "matched": []})


def main() -> None:
    try:
        raw = sys.stdin.buffer.read()
        request = json.loads(raw.decode("utf-8"))
    except Exception as exc:  # noqa: BLE001 - malformed parent request
        _fail(f"Could not read bot request: {exc}")
        return

    source = request.get("source") or ""
    error = validate_source(source)
    if error:
        _fail(error)
        return

    runtime.reset()
    try:
        ctx = runtime.Context.from_payload(request.get("context") or {})
        safe_globals = {
            "__name__": "__chatapp_bot__",
            "__doc__": None,
            "__package__": None,
            "__builtins__": SAFE_BUILTINS,
        }
        code = compile(source, "<bot>", "exec")
        exec(code, safe_globals, safe_globals)
        actions = runtime.dispatch(ctx)
        _write({
            "actions": actions,
            "errors": runtime.errors(),
            "matched": runtime.matched(),
        })
    except BaseException as exc:  # noqa: BLE001 - return script errors to the owner
        detail = traceback.format_exc(limit=5)
        _write({
            "actions": [],
            "errors": [f"{type(exc).__name__}: {exc}", detail[-4000:]],
            "matched": runtime.matched(),
        })


if __name__ == "__main__":
    main()
