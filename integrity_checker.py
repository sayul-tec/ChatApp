#!/usr/bin/env python3
"""ChatApp frontend integrity checker.

Compares ``python_backend/web`` with a separate ``trusted_web`` snapshot.  Any
modified or missing regular file is restored from the trusted snapshot using an
atomic replace.  Unexpected files are reported and left in place so a human can
decide what to do with them.

Safety rules:
  * Symlinks, junctions, and other reparse points are never followed.
  * Discovered files are only read as bytes; nothing is executed or imported.
  * The script creates no services, scheduled tasks, registry entries, or
    startup shortcuts.  ``--watch`` is a normal foreground loop.
  * Logs contain relative asset paths and hashes only, not secrets or system
    environment details.

Typical use::

    python integrity_checker.py                 # one check, restore as needed
    python integrity_checker.py --dry-run       # report only
    python integrity_checker.py --watch         # foreground loop, 60s default
    python integrity_checker.py --update-trusted --yes
"""
from __future__ import annotations

import argparse
import hashlib
import os
import shutil
import stat
import sys
import tempfile
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
DEFAULT_WEB = SCRIPT_DIR / "python_backend" / "web"
DEFAULT_TRUSTED = SCRIPT_DIR / "trusted_web"
DEFAULT_LOG = SCRIPT_DIR / "integrity.log"
CHUNK_SIZE = 1024 * 1024
TEMP_PREFIX = ".integrity-tmp-"
REPARSE_FLAG = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)


class ConfigError(Exception):
    """Invalid checker configuration."""


class UnsafePath(Exception):
    """A path would cross a symlink/reparse point or escape its root."""


class IntegrityError(Exception):
    """A trusted file changed while it was being used."""


@dataclass(frozen=True)
class FileEntry:
    size: int
    sha256: str


@dataclass
class Scan:
    files: dict[str, FileEntry] = field(default_factory=dict)
    unsafe: dict[str, str] = field(default_factory=dict)
    errors: dict[str, str] = field(default_factory=dict)


@dataclass
class Result:
    checked: int = 0
    modified: int = 0
    missing: int = 0
    restored: int = 0
    unexpected: int = 0
    unsafe: int = 0
    errors: int = 0


class Log:
    """Append-only, line-oriented log that never records environment data."""

    def __init__(self, path: Path, quiet: bool = False):
        self.path = path
        self.quiet = quiet
        path.parent.mkdir(parents=True, exist_ok=True)
        self._handle = path.open("a", encoding="utf-8", newline="\n")

    @staticmethod
    def _now() -> str:
        return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")

    def write(self, level: str, message: str) -> None:
        # Collapse newlines so a crafted filename cannot forge log lines.
        message = " ".join(str(message).splitlines())
        line = f"{self._now()} {level} {message}"
        self._handle.write(line + "\n")
        self._handle.flush()
        if not self.quiet:
            print(line)

    def close(self) -> None:
        self._handle.close()

    def __enter__(self) -> "Log":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()


def _abspath(path: Path) -> Path:
    return Path(os.path.abspath(str(path)))


def _normcase(path: Path) -> str:
    return os.path.normcase(os.path.abspath(str(path)))


def _lexically_within(root: Path, target: Path) -> bool:
    root_s = _normcase(root)
    target_s = _normcase(target)
    try:
        return os.path.commonpath([root_s, target_s]) == root_s
    except ValueError:
        return False


def _is_reparse(path: Path) -> bool:
    try:
        st = path.lstat()
    except OSError:
        return False
    if path.is_symlink():
        return True
    return bool(getattr(st, "st_file_attributes", 0) & REPARSE_FLAG)


def _is_reparse_entry(entry: os.DirEntry) -> bool:
    try:
        if entry.is_symlink():
            return True
        st = entry.stat(follow_symlinks=False)
    except OSError:
        return False
    return bool(getattr(st, "st_file_attributes", 0) & REPARSE_FLAG)


def _valid_rel(rel: Path) -> Path:
    if rel.is_absolute() or not rel.parts:
        raise UnsafePath("empty or absolute relative path")
    if any(part in ("", ".", "..") for part in rel.parts):
        raise UnsafePath(f"unsafe relative path: {rel.as_posix()}")
    return rel


def safe_join(root: Path, rel: Path, allow_target_reparse: bool = False) -> Path:
    """Join *rel* under *root* without following links or escaping the root."""
    rel = _valid_rel(rel)
    root = _abspath(root)
    target = _abspath(root / rel)
    if not _lexically_within(root, target):
        raise UnsafePath(f"path escapes root: {rel.as_posix()}")

    current = root
    for part in rel.parts[:-1]:
        current = current / part
        if _is_reparse(current):
            raise UnsafePath(f"path crosses a symlink or reparse point: {rel.as_posix()}")
        if current.exists() and not current.is_dir():
            raise UnsafePath(f"path parent is not a directory: {rel.as_posix()}")

    if not allow_target_reparse and _is_reparse(target):
        raise UnsafePath(f"path is a symlink or reparse point: {rel.as_posix()}")
    return target


def ensure_parent(root: Path, rel: Path) -> Path:
    """Create missing parent directories one level at a time, refusing links."""
    rel = _valid_rel(rel)
    current = _abspath(root)
    for part in rel.parts[:-1]:
        current = current / part
        if _is_reparse(current):
            raise UnsafePath(f"path crosses a symlink or reparse point: {rel.as_posix()}")
        if current.exists():
            if not current.is_dir():
                raise UnsafePath(f"path parent is not a directory: {rel.as_posix()}")
        else:
            current.mkdir()
            if _is_reparse(current):
                raise UnsafePath(f"created parent became a reparse point: {rel.as_posix()}")
    return current


def sha256_file(path: Path) -> str:
    if _is_reparse(path):
        raise UnsafePath(f"refusing to read a symlink or reparse point: {path.name}")
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(CHUNK_SIZE), b""):
            digest.update(chunk)
    return digest.hexdigest()


def read_verified(path: Path, expected_sha256: str) -> bytes:
    if _is_reparse(path):
        raise UnsafePath(f"refusing to read a symlink or reparse point: {path.name}")
    data = path.read_bytes()
    actual = hashlib.sha256(data).hexdigest()
    if actual != expected_sha256:
        raise IntegrityError("trusted file changed while it was being read")
    return data


def scan_tree(root: Path, label: str) -> Scan:
    """Hash regular files and report links, odd files, and read errors."""
    scan = Scan()
    root = _abspath(root)
    if not root.exists():
        scan.errors["."] = f"{label} directory does not exist"
        return scan
    if _is_reparse(root):
        scan.unsafe["."] = f"{label} root is a symlink or reparse point"
        return scan
    if not root.is_dir():
        scan.errors["."] = f"{label} path is not a directory"
        return scan

    stack = [root]
    while stack:
        current = stack.pop()
        try:
            with os.scandir(current) as iterator:
                entries = sorted(iterator, key=lambda entry: entry.name.casefold())
        except OSError as exc:
            rel = Path(current).relative_to(root).as_posix() or "."
            scan.errors[rel] = f"{label} directory read error: {exc.strerror or exc}"
            continue

        for entry in entries:
            path = Path(entry.path)
            try:
                rel = path.relative_to(root)
            except ValueError:
                scan.unsafe[entry.name] = f"{label} entry escaped root"
                continue
            rel_s = rel.as_posix()
            try:
                if _is_reparse_entry(entry):
                    scan.unsafe[rel_s] = f"{label} contains a symlink or reparse point; not followed"
                    continue
                if entry.is_dir(follow_symlinks=False):
                    stack.append(path)
                    continue
                if entry.is_file(follow_symlinks=False):
                    if not _lexically_within(root, path):
                        scan.unsafe[rel_s] = f"{label} file escaped root"
                        continue
                    st = entry.stat(follow_symlinks=False)
                    scan.files[rel_s] = FileEntry(st.st_size, sha256_file(path))
                    continue
                scan.unsafe[rel_s] = f"{label} contains a non-regular file; not read"
            except OSError as exc:
                scan.errors[rel_s] = f"{label} read error: {exc.strerror or exc}"
            except UnsafePath as exc:
                scan.unsafe[rel_s] = str(exc)
    return scan


def remove_reparse(path: Path) -> None:
    """Remove a link/junction itself, never the thing it points at."""
    if not _is_reparse(path):
        return
    if path.is_dir() and not path.is_symlink():
        os.rmdir(path)
    else:
        path.unlink()


def atomic_write(target: Path, data: bytes) -> None:
    """Write bytes to a temporary sibling and atomically replace the target."""
    fd, temp_name = tempfile.mkstemp(prefix=TEMP_PREFIX, dir=str(target.parent))
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_name, target)
    except BaseException:
        try:
            os.unlink(temp_name)
        except OSError:
            pass
        raise


def restore_file(web_root: Path, rel: str, trusted_root: Path, expected_sha256: str) -> None:
    rel_path = Path(rel)
    target = safe_join(web_root, rel_path, allow_target_reparse=True)
    ensure_parent(web_root, rel_path)
    if _is_reparse(target):
        remove_reparse(target)
    trusted_path = safe_join(trusted_root, rel_path)
    data = read_verified(trusted_path, expected_sha256)
    atomic_write(target, data)
    actual = sha256_file(target)
    if actual != expected_sha256:
        raise IntegrityError("post-write hash mismatch")


def check_once(web_root: Path, trusted_root: Path, logger: Log, dry_run: bool = False) -> int:
    web_root = _abspath(web_root)
    trusted_root = _abspath(trusted_root)

    if not trusted_root.exists():
        logger.write("ERROR", "trusted snapshot is missing; refusing to restore")
        return 2

    trusted_scan = scan_tree(trusted_root, "trusted")
    if trusted_scan.unsafe or trusted_scan.errors:
        for rel, reason in sorted(trusted_scan.unsafe.items()):
            logger.write("ERROR", f"trusted_unsafe path={rel} reason={reason}")
        for rel, reason in sorted(trusted_scan.errors.items()):
            logger.write("ERROR", f"trusted_error path={rel} reason={reason}")
        return 2
    if not trusted_scan.files:
        logger.write("ERROR", "trusted snapshot is empty; refusing to restore")
        return 2

    if not web_root.exists():
        if dry_run:
            logger.write("ERROR", "web directory is missing (dry-run: not created)")
            return 1
        try:
            web_root.mkdir()
        except OSError as exc:
            logger.write("ERROR", f"cannot create web directory: {type(exc).__name__}: {exc}")
            return 2

    web_scan = scan_tree(web_root, "web")
    if web_scan.errors.get(".") or web_scan.unsafe.get("."):
        reason = web_scan.errors.get(".") or web_scan.unsafe.get(".")
        logger.write("ERROR", f"web_root_invalid reason={reason}")
        return 2

    result = Result(checked=len(trusted_scan.files))
    trusted_names = set(trusted_scan.files)

    for rel in sorted(trusted_scan.files):
        trusted_entry = trusted_scan.files[rel]
        web_entry = web_scan.files.get(rel)
        unsafe_reason = web_scan.unsafe.get(rel)

        if web_entry is not None and web_entry.sha256 == trusted_entry.sha256:
            continue

        kind = "missing" if web_entry is None and not unsafe_reason else "modified"
        if kind == "missing":
            result.missing += 1
        else:
            result.modified += 1
        actual = web_entry.sha256 if web_entry else ("unsafe" if unsafe_reason else "missing")

        if dry_run:
            logger.write(
                "WARN",
                f"{kind} path={rel} expected={trusted_entry.sha256} actual={actual} dry_run=1",
            )
            continue

        try:
            restore_file(web_root, rel, trusted_root, trusted_entry.sha256)
        except Exception as exc:  # noqa: BLE001 - report, then keep checking other files
            result.errors += 1
            logger.write(
                "ERROR",
                f"restore_failed path={rel} error={type(exc).__name__}: {exc}",
            )
        else:
            result.restored += 1
            logger.write(
                "WARN",
                f"{kind} path={rel} expected={trusted_entry.sha256} actual={actual} restored=1",
            )

    for rel in sorted(set(web_scan.files) - trusted_names):
        result.unexpected += 1
        logger.write(
            "WARN",
            f"unexpected path={rel} sha256={web_scan.files[rel].sha256} left_in_place=1",
        )

    for rel in sorted(set(web_scan.unsafe) - trusted_names):
        if rel == ".":
            continue
        result.unsafe += 1
        logger.write(
            "WARN",
            f"unsafe path={rel} reason={web_scan.unsafe[rel]} left_in_place=1",
        )

    for rel, reason in sorted(web_scan.errors.items()):
        result.errors += 1
        logger.write("ERROR", f"web_error path={rel} reason={reason}")

    logger.write(
        "INFO",
        "summary "
        f"checked={result.checked} modified={result.modified} missing={result.missing} "
        f"restored={result.restored} unexpected={result.unexpected} "
        f"unsafe={result.unsafe} errors={result.errors} dry_run={int(dry_run)}",
    )

    if result.errors:
        return 1
    if result.unexpected or result.unsafe:
        return 1
    if dry_run and (result.modified or result.missing):
        return 1
    return 0


def update_trusted(web_root: Path, trusted_root: Path, logger: Log, assume_yes: bool) -> int:
    """Replace trusted_web with a verified snapshot of the current web files."""
    web_root = _abspath(web_root)
    trusted_root = _abspath(trusted_root)

    web_scan = scan_tree(web_root, "web")
    if web_scan.unsafe or web_scan.errors:
        for rel, reason in sorted(web_scan.unsafe.items()):
            logger.write("ERROR", f"web_unsafe path={rel} reason={reason}")
        for rel, reason in sorted(web_scan.errors.items()):
            logger.write("ERROR", f"web_error path={rel} reason={reason}")
        logger.write("ERROR", "trusted update refused: web snapshot is not clean")
        return 2
    if not web_scan.files:
        logger.write("ERROR", "trusted update refused: web snapshot has no files")
        return 2

    if not assume_yes:
        print(
            f"Replace the trusted snapshot with {len(web_scan.files)} files "
            "from the web directory? [y/N] ",
            end="",
            flush=True,
        )
        answer = sys.stdin.readline().strip().lower()
        if answer not in ("y", "yes"):
            logger.write("INFO", "trusted update cancelled")
            return 1

    parent = trusted_root.parent
    try:
        parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        logger.write("ERROR", f"cannot create trusted parent: {type(exc).__name__}: {exc}")
        return 2
    if _is_reparse(parent):
        logger.write("ERROR", "trusted parent is a symlink or reparse point")
        return 2
    if trusted_root.exists() and (not trusted_root.is_dir() or _is_reparse(trusted_root)):
        logger.write("ERROR", "trusted path is not a plain directory")
        return 2

    staging = Path(tempfile.mkdtemp(prefix=f".{trusted_root.name}.new-", dir=str(parent)))
    old = parent / f".{trusted_root.name}.old-{os.getpid()}-{int(time.time())}"
    try:
        for rel in sorted(web_scan.files):
            entry = web_scan.files[rel]
            rel_path = Path(rel)
            target = safe_join(staging, rel_path)
            ensure_parent(staging, rel_path)
            data = read_verified(web_root / rel_path, entry.sha256)
            atomic_write(target, data)

        staging_scan = scan_tree(staging, "staging")
        if staging_scan.unsafe or staging_scan.errors:
            raise IntegrityError("staging snapshot is not clean")
        if set(staging_scan.files) != set(web_scan.files):
            raise IntegrityError("staging snapshot does not match the web file list")

        if trusted_root.exists():
            os.replace(trusted_root, old)
        os.replace(staging, trusted_root)
        logger.write("INFO", f"trusted_updated files={len(web_scan.files)}")
        if old.exists():
            shutil.rmtree(old, ignore_errors=True)
        return 0
    except Exception as exc:  # noqa: BLE001 - report and roll back
        logger.write("ERROR", f"trusted_update_failed error={type(exc).__name__}: {exc}")
        if old.exists() and not trusted_root.exists():
            try:
                os.replace(old, trusted_root)
            except OSError:
                pass
        shutil.rmtree(staging, ignore_errors=True)
        return 2


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Compare the ChatApp web directory with a trusted snapshot, restore "
            "modified/missing files, and log relative paths and hashes. "
            "Symlinks are never followed and nothing is executed."
        )
    )
    parser.add_argument("--web", type=Path, default=DEFAULT_WEB, help="web directory to check")
    parser.add_argument("--trusted", type=Path, default=DEFAULT_TRUSTED, help="trusted snapshot directory")
    parser.add_argument("--log", type=Path, default=DEFAULT_LOG, help="append-only log file")
    parser.add_argument("--interval", type=float, default=60.0, help="seconds between checks in --watch mode")
    parser.add_argument("--watch", action="store_true", help="run continuously in the foreground")
    parser.add_argument("--dry-run", action="store_true", help="report problems without changing files")
    parser.add_argument(
        "--update-trusted",
        action="store_true",
        help="replace the trusted snapshot with a verified copy of the current web files",
    )
    parser.add_argument("--yes", action="store_true", help="skip the --update-trusted confirmation prompt")
    parser.add_argument("--quiet", action="store_true", help="do not echo log lines to stdout")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    web_root = _abspath(args.web)
    trusted_root = _abspath(args.trusted)
    log_path = _abspath(args.log)

    try:
        if _lexically_within(web_root, trusted_root) or _lexically_within(trusted_root, web_root):
            raise ConfigError("web and trusted directories must not overlap")
        if _lexically_within(web_root, log_path) or _lexically_within(trusted_root, log_path):
            raise ConfigError("log file must be outside the web and trusted directories")
        if _is_reparse(log_path):
            raise ConfigError("log file must not be a symlink or reparse point")
        if args.interval <= 0:
            raise ConfigError("--interval must be greater than zero")
        if args.update_trusted and (args.watch or args.dry_run):
            raise ConfigError("--update-trusted cannot be combined with --watch or --dry-run")
    except ConfigError as exc:
        print(f"configuration error: {exc}", file=sys.stderr)
        return 2

    try:
        with Log(log_path, quiet=args.quiet) as logger:
            if args.update_trusted:
                return update_trusted(web_root, trusted_root, logger, args.yes)
            if not args.watch:
                return check_once(web_root, trusted_root, logger, dry_run=args.dry_run)

            logger.write("INFO", f"watch_start interval={args.interval:g}")
            try:
                while True:
                    started = time.monotonic()
                    code = check_once(web_root, trusted_root, logger, dry_run=args.dry_run)
                    if code == 2:
                        logger.write("ERROR", "watch_stopped configuration error")
                        return code
                    elapsed = time.monotonic() - started
                    time.sleep(max(0.0, args.interval - elapsed))
            except KeyboardInterrupt:
                logger.write("INFO", "watch_stopped by user")
                return 130
    except OSError as exc:
        print(f"cannot open log file: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:  # noqa: BLE001 - never dump a traceback with local details
        print(f"fatal error: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
