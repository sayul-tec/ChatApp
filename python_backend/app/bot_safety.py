"""Source validation and the restricted Python environment used by bots.

Bot scripts are written by server owners, so they get a deliberately small
Python environment. This is not a perfect security sandbox (Python makes that
very hard), but it blocks the obvious escape routes, file/network imports and
dunder traversal. The script also runs in a separate process with a timeout,
so a bad loop cannot take the chat server down.
"""
from __future__ import annotations

import ast
import builtins

# Modules a bot may import. These are small C-backed or side-effect-free
# modules. Do not add modules like os, sys, re, json, random, collections,
# functools, dataclasses or typing: their module globals can expose the rest of
# the interpreter even if the script's own syntax looks harmless.
ALLOWED_IMPORTS = {
    "chatapp_bot",
    "chatapp_bot.filters",
    "datetime",
    "itertools",
    "math",
    "time",
}

# Public names that may be imported from chatapp_bot. Private submodules such
# as chatapp_bot._core must never be reachable from bot code.
CHATAPP_BOT_PUBLIC = {
    "*",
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
}

FORBIDDEN_NAMES = {
    "open",
    "eval",
    "exec",
    "compile",
    "__import__",
    "globals",
    "locals",
    "vars",
    "getattr",
    "setattr",
    "delattr",
    "input",
    "breakpoint",
    "help",
    "exit",
    "quit",
    "memoryview",
    "type",
    "object",
    "super",
    "classmethod",
    "staticmethod",
    "property",
}

FORBIDDEN_ATTRS = {
    "f_globals",
    "f_builtins",
    "f_locals",
    "gi_frame",
    "cr_frame",
    "ag_frame",
    "tb_frame",
    "func_globals",
    "func_code",
    "mro",
    "subclasses",
    # str.format can walk attributes (including dunder ones) inside braces.
    "format",
    "format_map",
    "modules",
    "system",
    "popen",
    "spawn",
    "fork",
    "read",
    "write",
    "remove",
    "unlink",
}


def validate_source(source: str) -> str:
    """Return an error message for unsafe/invalid source, or an empty string."""
    if not isinstance(source, str):
        return "Source must be text"
    if len(source) > 20_000:
        return "Bot source is too large (max 20,000 characters)"
    try:
        tree = ast.parse(source, filename="<bot>", mode="exec")
    except SyntaxError as exc:
        line = f" on line {exc.lineno}" if exc.lineno else ""
        return f"Syntax error{line}: {exc.msg}"
    except (TypeError, ValueError) as exc:
        return f"Could not read the source: {exc}"

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name not in ALLOWED_IMPORTS:
                    return f"Import '{alias.name}' is not allowed in bots"
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                return "Relative imports are not allowed in bots"
            module = node.module or ""
            if module not in ALLOWED_IMPORTS:
                return f"Import '{module}' is not allowed in bots"
            for alias in node.names:
                if alias.name.startswith("_"):
                    return f"Private name '{alias.name}' is not allowed in bots"
                if module == "chatapp_bot" and alias.name not in CHATAPP_BOT_PUBLIC:
                    return f"'{alias.name}' is not part of the public chatapp_bot API"
        elif isinstance(node, ast.Name):
            if node.id.startswith("_"):
                return f"Name '{node.id}' is not allowed in bots"
            if node.id in FORBIDDEN_NAMES:
                return f"'{node.id}' is not available in bots"
        elif isinstance(node, ast.Attribute):
            if node.attr.startswith("_"):
                return f"Private attribute '{node.attr}' is not allowed in bots"
            if node.attr in FORBIDDEN_ATTRS:
                return f"Attribute '{node.attr}' is not allowed in bots"
        elif isinstance(node, ast.Call):
            func = node.func
            if isinstance(func, ast.Name) and func.id in FORBIDDEN_NAMES:
                return f"Calling '{func.id}' is not allowed in bots"
    return ""


def _safe_import(name, globals=None, locals=None, fromlist=(), level=0):
    """Import only the exact modules in the allow-list above."""
    if level:
        raise ImportError("Relative imports are not allowed in bots")
    if name not in ALLOWED_IMPORTS:
        raise ImportError(f"Import '{name}' is not allowed in bots")
    for item in (fromlist or ()):
        if item.startswith("_"):
            raise ImportError(f"Private name '{item}' is not allowed in bots")
        if name == "chatapp_bot" and item not in CHATAPP_BOT_PUBLIC:
            raise ImportError(f"'{item}' is not part of the public chatapp_bot API")
    return builtins.__import__(name, globals, locals, fromlist, level)


def _safe_print(*args, **kwargs):
    """print() goes to stderr; stdout is reserved for the JSON result."""
    import sys
    kwargs.setdefault("file", sys.stderr)
    print(*args, **kwargs)


SAFE_BUILTINS = {
    "abs": abs,
    "all": all,
    "any": any,
    "ascii": ascii,
    "bin": bin,
    "bool": bool,
    "bytearray": bytearray,
    "bytes": bytes,
    "callable": callable,
    "chr": chr,
    "dict": dict,
    "divmod": divmod,
    "enumerate": enumerate,
    "filter": filter,
    "float": float,
    "format": format,
    "frozenset": frozenset,
    "hash": hash,
    "hex": hex,
    "id": id,
    "int": int,
    "isinstance": isinstance,
    "issubclass": issubclass,
    "iter": iter,
    "len": len,
    "list": list,
    "map": map,
    "max": max,
    "min": min,
    "next": next,
    "oct": oct,
    "ord": ord,
    "pow": pow,
    "print": _safe_print,
    "range": range,
    "repr": repr,
    "reversed": reversed,
    "round": round,
    "set": set,
    "slice": slice,
    "sorted": sorted,
    "str": str,
    "sum": sum,
    "tuple": tuple,
    "zip": zip,
    "True": True,
    "False": False,
    "None": None,
    "__build_class__": builtins.__build_class__,
    "__import__": _safe_import,
    "ArithmeticError": ArithmeticError,
    "AssertionError": AssertionError,
    "AttributeError": AttributeError,
    "Exception": Exception,
    "IndexError": IndexError,
    "KeyError": KeyError,
    "LookupError": LookupError,
    "NameError": NameError,
    "NotImplementedError": NotImplementedError,
    "RuntimeError": RuntimeError,
    "StopIteration": StopIteration,
    "TypeError": TypeError,
    "UnicodeError": UnicodeError,
    "ValueError": ValueError,
    "ZeroDivisionError": ZeroDivisionError,
}
