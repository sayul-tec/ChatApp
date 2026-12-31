"""Safe loader for local ``.env`` configuration files.

The loader is intentionally small and dependency-free.  It never executes
shell code, never expands variables, never logs file contents, and never
overrides variables that are already present in the process environment by
default.  Error messages identify only the file and line number so a malformed
line cannot leak a secret into startup logs.
"""
from __future__ import annotations

import os
import re
from pathlib import Path

__all__ = ["EnvConfigError", "load_env_file", "parse_env_file"]

_KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_ESCAPES = {"n": "\n", "r": "\r", "t": "\t", "\\": "\\", '"': '"', "'": "'"}
_MAX_ENV_FILE_BYTES = 1_000_000


class EnvConfigError(RuntimeError):
    """Raised when a local environment file cannot be safely parsed."""


def _error(path: Path, line_no: int, message: str) -> EnvConfigError:
    return EnvConfigError(f"{path.name}:{line_no}: {message}")


def _parse_value(raw: str, path: Path, line_no: int) -> str:
    value = raw.strip()
    if not value:
        return ""
    if value[0] in ("'", '"'):
        quote = value[0]
        # Find the closing quote without treating an escaped double quote as
        # the end of a double-quoted value.
        result: list[str] = []
        i = 1
        closed = False
        while i < len(value):
            ch = value[i]
            if quote == '"' and ch == "\\":
                if i + 1 >= len(value):
                    raise _error(path, line_no, "unterminated escape sequence")
                nxt = value[i + 1]
                if nxt not in _ESCAPES:
                    raise _error(path, line_no, "unsupported escape sequence")
                result.append(_ESCAPES[nxt])
                i += 2
                continue
            if ch == quote:
                rest = value[i + 1:].strip()
                if rest and not rest.startswith("#"):
                    raise _error(path, line_no, "unexpected text after closing quote")
                closed = True
                break
            result.append(ch)
            i += 1
        if not closed:
            raise _error(path, line_no, "unterminated quoted value")
        parsed = "".join(result)
    else:
        # Inline comments in unquoted values start at whitespace + '#'.
        comment = re.search(r"\s+#", value)
        if comment:
            value = value[:comment.start()].rstrip()
        parsed = value
    if any(ch in parsed for ch in ("\x00", "\r", "\n")):
        raise _error(path, line_no, "value contains control characters")
    return parsed


def parse_env_file(path: str | os.PathLike[str]) -> dict[str, str]:
    """Parse *path* and return key/value pairs without changing ``os.environ``."""
    env_path = Path(path)
    if not env_path.is_file():
        raise EnvConfigError(f"Environment file not found: {env_path.name}")
    try:
        if env_path.stat().st_size > _MAX_ENV_FILE_BYTES:
            raise EnvConfigError(f"Environment file is too large: {env_path.name}")
        content = env_path.read_text(encoding="utf-8-sig")
    except EnvConfigError:
        raise
    except (OSError, UnicodeError):
        raise EnvConfigError(f"Environment file could not be read: {env_path.name}") from None
    if "\x00" in content:
        raise EnvConfigError(f"{env_path.name}: environment file contains a NUL byte")

    values: dict[str, str] = {}
    for line_no, raw_line in enumerate(content.splitlines(), 1):
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.lower().startswith("export "):
            line = line[7:].lstrip()
        if "=" not in line:
            raise _error(env_path, line_no, "expected KEY=VALUE")
        key, raw_value = line.split("=", 1)
        key = key.strip()
        if not _KEY_RE.fullmatch(key):
            raise _error(env_path, line_no, "invalid variable name")
        values[key] = _parse_value(raw_value, env_path, line_no)
    return values


def load_env_file(
    path: str | os.PathLike[str],
    *,
    required: bool = False,
    override: bool = False,
) -> bool:
    """Load key/value pairs from *path* into ``os.environ``.

    Returns True when the file existed and was loaded.  A missing file is
    ignored unless *required* is true.  Existing environment variables win
    unless *override* is true, which lets OS-level secret injection take
    precedence over a local file.
    """
    env_path = Path(path)
    if not env_path.exists():
        if required:
            raise EnvConfigError(f"Environment file not found: {env_path.name}")
        return False
    if not env_path.is_file():
        raise EnvConfigError("Configured environment path is not a regular file")
    values = parse_env_file(env_path)
    for key, value in values.items():
        if override or key not in os.environ:
            os.environ[key] = value
    return True
