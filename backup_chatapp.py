#!/usr/bin/env python3
"""Create a consistent, encrypted and authenticated local ChatApp backup.

The database is copied with SQLite's online backup API (safe while the server
is running), checked with ``PRAGMA quick_check``, zipped together with the
uploads folder, and encrypted with AES-256-GCM under a key derived from an
operator-supplied passphrase using Argon2id. Every chunk is authenticated and
bound to its index/final marker, so truncation, reordering and tampering fail.

Passphrase sources (never hard-coded):
  * CHATAPP_BACKUP_KEY environment variable, or
  * --key-file pointing at a private file (first line is used).

The encrypted archive contains private chat data, password hashes, TOTP/2FA
state and the VAPID private key. Keep the backup passphrase separate from the
backup folder. Old unencrypted ``chatapp-backup-*.zip`` files are never pruned
or modified by this tool.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import secrets
import sqlite3
import struct
import sys
import tempfile
import time
import zipfile
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DEFAULT_DB = ROOT / "python_backend" / "chat.db"
DEFAULT_UPLOADS = ROOT / "python_backend" / "uploads"
DEFAULT_OUT = ROOT / "backups"
PREFIX = "chatapp-backup-"
LOCK_NAME = ".backup.lock"
MAGIC = b"CHATBK01"
FORMAT_VERSION = 1
CHUNK_SIZE = 4 * 1024 * 1024
MIN_PASSPHRASE_CHARS = 16


def log(path: Path | None, message: str, quiet: bool = False) -> None:
    line = f"{datetime.now(timezone.utc).isoformat(timespec='seconds')} {message}"
    if path:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8", newline="\n") as handle:
            handle.write(line + "\n")
    if not quiet:
        print(line)


def check_regular_file(path: Path) -> None:
    """Refuse links/reparse points so a backup cannot read outside the tree."""
    try:
        st = path.lstat()
    except OSError:
        return
    if path.is_symlink() or getattr(st, "st_file_attributes", 0) & 0x400:
        raise RuntimeError(f"refusing to back up a link: {path.name}")


def copy_database(source: Path, destination: Path) -> None:
    if not source.is_file():
        raise FileNotFoundError(f"database not found: {source}")
    check_regular_file(source)
    src = sqlite3.connect(str(source))
    dst = sqlite3.connect(str(destination))
    try:
        src.backup(dst)
        result = dst.execute("PRAGMA quick_check").fetchone()
        if not result or str(result[0]).lower() != "ok":
            raise RuntimeError("database quick_check did not return ok")
    finally:
        dst.close()
        src.close()


def iter_uploads(root: Path):
    if not root.exists():
        return
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        try:
            st = path.lstat()
        except OSError:
            continue
        if path.is_symlink() or getattr(st, "st_file_attributes", 0) & 0x400:
            log(None, f"skip_link path={path.relative_to(root).as_posix()}")
            continue
        yield path


def load_passphrase(key_file: Path | None = None) -> str:
    """Read the backup passphrase from a private file or environment."""
    value = ""
    if key_file:
        check_regular_file(key_file)
        value = key_file.read_text(encoding="utf-8").splitlines()[0].strip()
    if not value:
        value = (os.environ.get("CHATAPP_BACKUP_KEY") or "").strip()
    if not value:
        raise RuntimeError(
            "CHATAPP_BACKUP_KEY is required (or pass --key-file) to encrypt backups"
        )
    if len(value) < MIN_PASSPHRASE_CHARS:
        raise RuntimeError(
            f"backup passphrase must be at least {MIN_PASSPHRASE_CHARS} characters"
        )
    return value


def _derive_key(passphrase: str, salt: bytes, params: dict) -> bytes:
    kdf = params.get("kdf")
    if kdf == "argon2id":
        try:
            from argon2.low_level import Type, hash_secret_raw
        except Exception as exc:  # pragma: no cover - environment dependent
            raise RuntimeError("argon2-cffi is required for backup encryption") from exc
        return hash_secret_raw(
            secret=passphrase.encode("utf-8"),
            salt=salt,
            time_cost=int(params.get("time_cost", 3)),
            memory_cost=int(params.get("memory_cost", 65536)),
            parallelism=int(params.get("parallelism", 4)),
            hash_len=32,
            type=Type.ID,
        )
    if kdf == "pbkdf2-sha256":
        iterations = int(params.get("iterations", 600_000))
        return hashlib.pbkdf2_hmac(
            "sha256", passphrase.encode("utf-8"), salt, iterations, dklen=32
        )
    raise RuntimeError("unsupported backup KDF")


def _default_kdf_params() -> dict:
    try:
        import argon2  # noqa: F401
        return {
            "kdf": "argon2id",
            "time_cost": 3,
            "memory_cost": 65536,
            "parallelism": 4,
        }
    except Exception:
        return {"kdf": "pbkdf2-sha256", "iterations": 600_000}


def _aesgcm():
    try:
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    except Exception as exc:  # pragma: no cover
        raise RuntimeError("cryptography is required for backup encryption") from exc
    return AESGCM


def encrypt_file(plain_path: Path, encrypted_path: Path, passphrase: str) -> None:
    """Encrypt plain_path to encrypted_path (AES-256-GCM, chunked, authenticated)."""
    AESGCM = _aesgcm()
    plain_size = plain_path.stat().st_size
    salt = secrets.token_bytes(16)
    nonce_prefix = secrets.token_bytes(8)
    params = _default_kdf_params()
    params["salt"] = base64.b64encode(salt).decode("ascii")
    params["nonce_prefix"] = base64.b64encode(nonce_prefix).decode("ascii")
    params["plaintext_size"] = plain_size
    key = _derive_key(passphrase, salt, params)
    aead = AESGCM(key)

    header_dict = {
        "v": FORMAT_VERSION,
        "cipher": "AES-256-GCM",
        "chunk_size": CHUNK_SIZE,
        **params,
    }
    header_bytes = json.dumps(header_dict, sort_keys=True, separators=(",", ":")).encode("utf-8")
    prefix = MAGIC + struct.pack(">I", len(header_bytes)) + header_bytes
    total_chunks = max(1, (plain_size + CHUNK_SIZE - 1) // CHUNK_SIZE)

    with plain_path.open("rb") as src, encrypted_path.open("wb") as dst:
        dst.write(prefix)
        dst.write(struct.pack(">Q", plain_size))
        for index in range(total_chunks):
            data = src.read(CHUNK_SIZE)
            if index < total_chunks - 1 and len(data) != CHUNK_SIZE:
                raise RuntimeError("backup source changed size during encryption")
            final = 1 if index == total_chunks - 1 else 0
            nonce = nonce_prefix + struct.pack(">I", index)
            aad = header_bytes + struct.pack(">II", index, final) + struct.pack(">Q", plain_size)
            ciphertext = aead.encrypt(nonce, data, aad)
            dst.write(struct.pack(">I", len(ciphertext)))
            dst.write(ciphertext)
        dst.flush()
        os.fsync(dst.fileno())


def decrypt_file(encrypted_path: Path, plain_path: Path, passphrase: str) -> None:
    """Authenticate and decrypt a backup to plain_path; fail on any tampering."""
    AESGCM = _aesgcm()
    with encrypted_path.open("rb") as src:
        magic = src.read(len(MAGIC))
        if magic != MAGIC:
            raise RuntimeError("not a recognised encrypted ChatApp backup")
        raw_len = src.read(4)
        if len(raw_len) != 4:
            raise RuntimeError("truncated backup header")
        header_len = struct.unpack(">I", raw_len)[0]
        if header_len > 65536:
            raise RuntimeError("invalid backup header length")
        header_bytes = src.read(header_len)
        if len(header_bytes) != header_len:
            raise RuntimeError("truncated backup header")
        header = json.loads(header_bytes.decode("utf-8"))
        if int(header.get("v", 0)) != FORMAT_VERSION:
            raise RuntimeError("unsupported backup format version")
        if header.get("cipher") != "AES-256-GCM":
            raise RuntimeError("unsupported backup cipher")
        if not header_bytes:
            raise RuntimeError("missing backup header")
        raw_size = src.read(8)
        if len(raw_size) != 8 or struct.unpack(">Q", raw_size)[0] != int(header.get("plaintext_size")):
            raise RuntimeError("backup size header mismatch")
        salt_b64 = header.get("salt") or ""
        nonce_b64 = header.get("nonce_prefix") or ""
        salt = base64.b64decode(salt_b64, validate=True)
        nonce_prefix = base64.b64decode(nonce_b64, validate=True)
        if len(salt) != 16 or len(nonce_prefix) != 8:
            raise RuntimeError("invalid backup KDF/nonce parameters")
        chunk_size = int(header.get("chunk_size") or 0)
        if chunk_size <= 0 or chunk_size > 64 * 1024 * 1024:
            raise RuntimeError("invalid backup chunk size")
        plain_size = int(header.get("plaintext_size"))
        params = dict(header)
        key = _derive_key(passphrase, salt, params)
        aead = AESGCM(key)
        total_chunks = max(1, (plain_size + chunk_size - 1) // chunk_size)
        written = 0
        with plain_path.open("wb") as dst:
            for index in range(total_chunks):
                raw_ct_len = src.read(4)
                if len(raw_ct_len) != 4:
                    raise RuntimeError("backup is truncated")
                ct_len = struct.unpack(">I", raw_ct_len)[0]
                if ct_len < 16 or ct_len > chunk_size + 16:
                    raise RuntimeError("invalid backup chunk length")
                ciphertext = src.read(ct_len)
                if len(ciphertext) != ct_len:
                    raise RuntimeError("backup is truncated")
                final = 1 if index == total_chunks - 1 else 0
                nonce = nonce_prefix + struct.pack(">I", index)
                aad = header_bytes + struct.pack(">II", index, final) + struct.pack(">Q", plain_size)
                try:
                    data = aead.decrypt(nonce, ciphertext, aad)
                except Exception as exc:
                    raise RuntimeError("backup authentication failed") from exc
                if len(data) > chunk_size:
                    raise RuntimeError("invalid decrypted chunk size")
                dst.write(data)
                written += len(data)
            if src.read(1):
                raise RuntimeError("backup contains unexpected trailing data")
        if written != plain_size:
            raise RuntimeError("backup plaintext size mismatch")


def prune(out_dir: Path, keep: int, logger: Path | None, quiet: bool) -> None:
    # Only prune new encrypted archives; legacy .zip backups are left untouched.
    archives = sorted(out_dir.glob(PREFIX + "*.zip.enc"),
                      key=lambda p: p.stat().st_mtime, reverse=True)
    for old in archives[keep:]:
        try:
            old.unlink()
            log(logger, f"pruned file={old.name}", quiet=quiet)
        except OSError as exc:
            log(logger, f"prune_failed file={old.name} error={type(exc).__name__}", quiet=quiet)


def acquire_lock(out_dir: Path):
    lock = out_dir / LOCK_NAME
    try:
        fd = os.open(str(lock), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        try:
            if time.time() - lock.stat().st_mtime > 6 * 3600:
                lock.unlink()
                fd = os.open(str(lock), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            else:
                raise RuntimeError("another backup is already running")
        except FileNotFoundError:
            fd = os.open(str(lock), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(str(os.getpid()))
    return lock


def create_backup(args, passphrase: str) -> int:
    out_dir = args.out.resolve()
    db_path = args.db.resolve()
    uploads_path = args.uploads.resolve()
    try:
        out_dir.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        print(f"cannot create backup folder: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    if out_dir.is_symlink():
        print("backup folder must not be a symlink", file=sys.stderr)
        return 2

    log_path = out_dir / "backup.log"
    try:
        lock = acquire_lock(out_dir)
    except RuntimeError as exc:
        log(log_path, f"backup_failed reason={exc}", quiet=args.quiet)
        return 3

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    archive = out_dir / f"{PREFIX}{stamp}.zip.enc"
    tmp_archive = out_dir / f".{archive.name}.tmp"
    tmp_db = out_dir / f".chat-{os.getpid()}.db"
    tmp_zip = out_dir / f".chatapp-{os.getpid()}.zip"
    tmp_enc = out_dir / f".chatapp-{os.getpid()}.enc.tmp"
    try:
        log(log_path, f"backup_start archive={archive.name}", quiet=args.quiet)
        copy_database(db_path, tmp_db)
        uploads = 0
        upload_bytes = 0
        with zipfile.ZipFile(tmp_zip, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
            zf.write(tmp_db, arcname="chat.db")
            if not args.no_uploads:
                for path in iter_uploads(uploads_path):
                    rel = path.relative_to(uploads_path)
                    zf.write(path, arcname="uploads/" + rel.as_posix())
                    uploads += 1
                    upload_bytes += path.stat().st_size
            manifest = {
                "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "database": "chat.db",
                "database_bytes": tmp_db.stat().st_size,
                "uploads_included": not args.no_uploads,
                "upload_files": uploads,
                "upload_bytes": upload_bytes,
                "format": 2,
                "encrypted": True,
            }
            zf.writestr("manifest.json", json.dumps(manifest, indent=2) + "\n")
        with zipfile.ZipFile(tmp_zip, "r") as zf:
            bad = zf.testzip()
            if bad:
                raise RuntimeError(f"zip verification failed at {bad}")
        encrypt_file(tmp_zip, tmp_enc, passphrase)
        os.replace(tmp_enc, archive)
        try:
            os.chmod(archive, 0o600)
        except OSError:
            pass
        size = archive.stat().st_size
        log(log_path, f"backup_ok archive={archive.name} bytes={size} uploads={uploads} encrypted=true",
            quiet=args.quiet)
        if args.keep > 0:
            prune(out_dir, args.keep, log_path, args.quiet)
        return 0
    except Exception as exc:  # noqa: BLE001 - log type/message without secrets
        log(log_path, f"backup_failed error={type(exc).__name__}: {exc}", quiet=args.quiet)
        return 1
    finally:
        for path in (tmp_archive, tmp_db, tmp_zip, tmp_enc):
            try:
                path.unlink()
            except OSError:
                pass
        try:
            lock.unlink()
        except OSError:
            pass


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Create encrypted/authenticated local ChatApp backups, or decrypt one."
    )
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--uploads", type=Path, default=DEFAULT_UPLOADS)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--keep", type=int, default=14,
                        help="number of encrypted archives to keep (default 14)")
    parser.add_argument("--no-uploads", action="store_true", help="back up the database only")
    parser.add_argument("--quiet", action="store_true")
    parser.add_argument("--key-file", type=Path, default=None,
                        help="read backup passphrase from this private file")
    parser.add_argument("--decrypt", type=Path, default=None,
                        help="decrypt an existing archive (requires --output)")
    parser.add_argument("--output", type=Path, default=None,
                        help="destination path for --decrypt")
    args = parser.parse_args(argv)

    try:
        passphrase = load_passphrase(args.key_file)
    except Exception as exc:
        print(f"backup key error: {exc}", file=sys.stderr)
        return 2

    if args.decrypt:
        if not args.output:
            print("--decrypt requires --output", file=sys.stderr)
            return 2
        tmp_out = args.output.with_name("." + args.output.name + ".tmp")
        try:
            decrypt_file(args.decrypt, tmp_out, passphrase)
            os.replace(tmp_out, args.output)
            return 0
        except Exception as exc:
            print(f"decrypt failed: {type(exc).__name__}: {exc}", file=sys.stderr)
            return 1
        finally:
            try:
                tmp_out.unlink()
            except OSError:
                pass
    return create_backup(args, passphrase)


if __name__ == "__main__":
    sys.exit(main())
