"""Drop-in server modules.

Every Python file in the ``modules/`` folder that carries the correct
``MODULE_KEY`` is imported when the FastAPI app starts. A module may define
``setup(app)`` (or ``register(app)``) to add routes, startup hooks, etc.

Supported layouts::

    modules/foo.py           -> loaded as "foo"
    modules/foo/module.py    -> loaded as "foo" (extra files may sit next to it)

Files and folders starting with ``_`` are ignored. A module that is missing
its key, has the wrong key, or raises while loading is skipped and logged -
the server keeps starting.

There is no built-in default key. Set a strong operator-generated
``CHATAPP_MODULE_KEY`` (at least 16 characters, never a known default) to
enable modules. Without it no module files are imported. The modules folder
must be writable only by trusted operators; review every module before enabling.
"""
from __future__ import annotations

import ast
import importlib.util
import logging
import os
import sys
from pathlib import Path

MODULES_DIR = Path(__file__).resolve().parent.parent / "modules"
KEY_ENV = "CHATAPP_MODULE_KEY"
MIN_KEY_LENGTH = 16
_KNOWN_INSECURE_KEYS = {
    "chatapp-module-key",
    "changeme",
    "change_me",
    "change-me",
    "secret",
    "modules",
}

# Modules loaded successfully, keyed by their folder/file name. Other parts of
# the app (for example the bot safety pipeline) can look up trusted modules.
LOADED_MODULES: dict[str, object] = {}

logger = logging.getLogger("chatapp.modules")
if not logger.handlers:
    _handler = logging.StreamHandler()
    _handler.setFormatter(logging.Formatter("%(levelname)s:     [modules] %(message)s"))
    logger.addHandler(_handler)
    logger.setLevel(logging.INFO)
    logger.propagate = False


def expected_key() -> str:
    """Return the configured module key, or '' when unset/weak (fail closed)."""
    value = (os.environ.get(KEY_ENV) or "").strip()
    if not value:
        return ""
    if len(value) < MIN_KEY_LENGTH or value.lower() in _KNOWN_INSECURE_KEYS:
        logger.warning("%s is too weak or is a known default; modules disabled", KEY_ENV)
        return ""
    return value


def candidates(folder: Path | None = None) -> list[tuple[str, Path]]:
    """Return (module name, file path) pairs found in the modules folder."""
    folder = folder or MODULES_DIR
    found: dict[str, Path] = {}
    if not folder.is_dir():
        return []
    for path in sorted(folder.glob("*.py")):
        if path.name.startswith("_"):
            continue
        found.setdefault(path.stem, path)
    for path in sorted(folder.glob("*/module.py")):
        if path.parent.name.startswith("_"):
            continue
        if path.parent.name in found:
            logger.warning("module '%s': both %s and %s exist, using the package",
                           path.parent.name, found[path.parent.name], path)
        found[path.parent.name] = path
    return sorted(found.items())


def read_key(path: Path) -> str | None:
    """Read the top-level ``MODULE_KEY = "..."`` string without executing the file."""
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    except (OSError, SyntaxError, UnicodeDecodeError) as exc:
        logger.warning("module '%s': cannot read (%s)", path.name, exc)
        return None
    for node in tree.body:
        targets = []
        if isinstance(node, ast.Assign):
            targets = node.targets
        elif isinstance(node, ast.AnnAssign):
            targets = [node.target]
        for target in targets:
            if isinstance(target, ast.Name) and target.id == "MODULE_KEY":
                try:
                    value = ast.literal_eval(node.value)
                except (ValueError, SyntaxError):
                    continue
                if isinstance(value, str):
                    return value
    return None


def load_modules(app=None, folder: Path | None = None) -> list[str]:
    """Import every trusted module; call ``setup(app)`` when provided.

    Returns the names of the modules that were loaded successfully.
    """
    folder = folder or MODULES_DIR
    if not folder.is_dir():
        logger.info("no modules folder at %s - skipping", folder)
        return []

    key = expected_key()
    if not key:
        logger.warning("%s is not configured or too weak; no modules loaded", KEY_ENV)
        return []
    loaded: list[str] = []
    for name, path in candidates(folder):
        module_key = read_key(path)
        if module_key is None:
            logger.warning("module '%s' skipped: no MODULE_KEY defined", name)
            continue
        if module_key != key:
            logger.warning("module '%s' skipped: wrong key", name)
            continue
        sys_name = f"chatapp_module_{name}"
        try:
            spec = importlib.util.spec_from_file_location(sys_name, path)
            if spec is None or spec.loader is None:
                logger.warning("module '%s' skipped: not importable", name)
                continue
            module = importlib.util.module_from_spec(spec)
            sys.modules[sys_name] = module
            spec.loader.exec_module(module)
            setup = getattr(module, "setup", None) or getattr(module, "register", None)
            if callable(setup) and app is not None:
                setup(app)
            LOADED_MODULES[name] = module
            loaded.append(name)
            logger.info("loaded module '%s' from %s", name, path)
        except Exception:
            sys.modules.pop(sys_name, None)
            LOADED_MODULES.pop(name, None)
            logger.exception("module '%s' failed to load - skipped", name)

    if loaded:
        logger.info("modules active: %s", ", ".join(loaded))
    else:
        logger.info("no modules loaded (folder: %s)", folder)
    return loaded


if __name__ == "__main__":
    # Quick status check:  venv\Scripts\python.exe -m app.module_loader
    key = expected_key()
    print(f"modules folder: {MODULES_DIR}")
    print(f"expected key:   {key!r}")
    entries = candidates()
    if not entries:
        print("no modules found")
    for name, path in entries:
        found = read_key(path)
        if found == key:
            state = "OK"
        elif found is None:
            state = "SKIP (no MODULE_KEY)"
        else:
            state = "SKIP (wrong key)"
        print(f"  {name:<24} {state:<22} {path}")
