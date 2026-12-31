"""Safe, explicit SQLite schema migration tooling for ChatApp.

The normal application startup never migrates or otherwise mutates an existing
database. A completely empty database is initialized from the SQLAlchemy
metadata; any non-empty database must already match schema version 2 or startup
fails closed with instructions to run this tool explicitly.

Production migration procedure (documented in PRODUCTION_READINESS_PLAN.md):

1. Stop ChatApp (or every writer process) and keep an operator copy.
2. Run this module WITHOUT ``--apply`` (or with ``--dry-run``) to inspect the
   pending changes. Dry-run uses a read-only SQLite connection and writes
   nothing.
3. Run with ``--apply --backup-dir <private-dir>``. It acquires a migration
   lock, opens a ``BEGIN IMMEDIATE`` transaction (blocking writers), creates a
   complete SQLite online-backup snapshot and verifies it before changing
   anything, then applies only additive migrations and verifies the final
   schema inside the same transaction.
4. On failure the transaction is rolled back and the snapshot path is reported.
   ``--restore-backup <snapshot> --output <new-db-path>`` restores a snapshot to
   a NEW path and refuses to overwrite an existing file.

No default database path is used by this CLI: ``--db`` is mandatory so it can
never accidentally open the live database through a default argument.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sqlite3
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SCHEMA_VERSION = 2
MIGRATION_NAME = "auth_abuse_protection"
LEGACY_V1_MIGRATION_NAME = "security_hardening_baseline"

SCHEMA_MIGRATIONS_DDL = """
CREATE TABLE IF NOT EXISTS schema_migrations (
    version INTEGER PRIMARY KEY,
    name VARCHAR(128) NOT NULL,
    applied_at VARCHAR(64) NOT NULL,
    backup_sha256 VARCHAR(64) NOT NULL DEFAULT ''
)
""".strip()

# Tables that may legitimately be absent from an older supported database and
# can be created as empty tables without losing data. Any other missing model
# table means the database is not a supported ChatApp legacy schema.
LEGACY_MISSING_TABLES = frozenset({
    "auth_rate_limits",
    "auth_sessions",
    "e2ee_device_sessions",
    "refresh_tokens",
    "ws_tickets",
})

# Extra column observed in supported legacy databases. It is preserved in place;
# migrations never drop or rewrite it.
LEGACY_EXTRA_COLUMNS = frozenset({
    ("cutscenes", "scheduled_at"),
})

# Every schema addition that can be applied safely to an older database.
# Each entry is (table, column, idempotent ALTER TABLE DDL). Only additive
# columns belong here; destructive rewrites/table rebuilds are deliberately
# unsupported by this tooling.
ADDITIVE_COLUMNS: dict[str, list[tuple[str, str]]] = {
    "users": [
        ("totp_secret", "ALTER TABLE users ADD COLUMN totp_secret VARCHAR(64) DEFAULT ''"),
        ("totp_enabled", "ALTER TABLE users ADD COLUMN totp_enabled BOOLEAN DEFAULT 0"),
        ("backup_codes", "ALTER TABLE users ADD COLUMN backup_codes TEXT DEFAULT '[]'"),
        ("email_2fa_enabled", "ALTER TABLE users ADD COLUMN email_2fa_enabled BOOLEAN DEFAULT 0"),
        ("otp_hash", "ALTER TABLE users ADD COLUMN otp_hash VARCHAR(255) DEFAULT ''"),
        ("otp_expires_at", "ALTER TABLE users ADD COLUMN otp_expires_at DATETIME"),
        ("otp_sent_at", "ALTER TABLE users ADD COLUMN otp_sent_at DATETIME"),
        ("otp_attempts", "ALTER TABLE users ADD COLUMN otp_attempts INTEGER DEFAULT 0"),
        ("sudo_until", "ALTER TABLE users ADD COLUMN sudo_until DATETIME"),
        ("deactivated", "ALTER TABLE users ADD COLUMN deactivated BOOLEAN DEFAULT 0"),
        ("notification_prefs", "ALTER TABLE users ADD COLUMN notification_prefs TEXT DEFAULT '{}'"),
        ("ipv4", "ALTER TABLE users ADD COLUMN ipv4 VARCHAR(64) DEFAULT ''"),
        ("ipv6", "ALTER TABLE users ADD COLUMN ipv6 VARCHAR(128) DEFAULT ''"),
        ("ip_last_seen", "ALTER TABLE users ADD COLUMN ip_last_seen DATETIME"),
        ("ip_source", "ALTER TABLE users ADD COLUMN ip_source VARCHAR(16) DEFAULT ''"),
        ("token_version", "ALTER TABLE users ADD COLUMN token_version INTEGER NOT NULL DEFAULT 0"),
        ("e2ee_directory_revision", "ALTER TABLE users ADD COLUMN e2ee_directory_revision INTEGER NOT NULL DEFAULT 0"),
    ],
    "e2ee_devices": [
        ("auth_session_id", "ALTER TABLE e2ee_devices ADD COLUMN auth_session_id VARCHAR(32) NOT NULL DEFAULT ''"),
    ],
    "servers": [
        ("is_public", "ALTER TABLE servers ADD COLUMN is_public BOOLEAN DEFAULT 0"),
        ("automod", "ALTER TABLE servers ADD COLUMN automod TEXT DEFAULT '{}'"),
    ],
    "channels": [
        ("thread_root_id", "ALTER TABLE channels ADD COLUMN thread_root_id VARCHAR(32) DEFAULT ''"),
        ("thread_archived", "ALTER TABLE channels ADD COLUMN thread_archived BOOLEAN DEFAULT 0"),
        ("thread_locked", "ALTER TABLE channels ADD COLUMN thread_locked BOOLEAN DEFAULT 0"),
        ("slowmode_seconds", "ALTER TABLE channels ADD COLUMN slowmode_seconds INTEGER DEFAULT 0"),
    ],
    "notifications": [
        ("data", "ALTER TABLE notifications ADD COLUMN data TEXT DEFAULT '{}'"),
    ],
    "server_members": [
        ("muted_until", "ALTER TABLE server_members ADD COLUMN muted_until DATETIME"),
        ("mute_reason", "ALTER TABLE server_members ADD COLUMN mute_reason VARCHAR(255) DEFAULT ''"),
        ("muted_by", "ALTER TABLE server_members ADD COLUMN muted_by VARCHAR(64) DEFAULT ''"),
    ],
    "messages": [
        ("bot_id", "ALTER TABLE messages ADD COLUMN bot_id VARCHAR(32)"),
        ("forwarded_from", "ALTER TABLE messages ADD COLUMN forwarded_from VARCHAR(255) DEFAULT ''"),
        ("forwarded_from_id", "ALTER TABLE messages ADD COLUMN forwarded_from_id VARCHAR(32) DEFAULT ''"),
        ("protocol_version", "ALTER TABLE messages ADD COLUMN protocol_version INTEGER NOT NULL DEFAULT 0"),
        ("sender_device_id", "ALTER TABLE messages ADD COLUMN sender_device_id VARCHAR(64) NOT NULL DEFAULT ''"),
        ("e2ee_sent_at", "ALTER TABLE messages ADD COLUMN e2ee_sent_at VARCHAR(64) NOT NULL DEFAULT ''"),
    ],
    "trusted_devices": [
        ("name", "ALTER TABLE trusted_devices ADD COLUMN name VARCHAR(64) DEFAULT ''"),
    ],
    "attachments": [
        ("duration", "ALTER TABLE attachments ADD COLUMN duration FLOAT DEFAULT 0"),
    ],
}

_ADDITIVE_COLUMN_MAP: dict[str, dict[str, str]] = {
    table: {column: ddl for column, ddl in columns}
    for table, columns in ADDITIVE_COLUMNS.items()
}

_MIGRATION_HISTORY: dict[int, str] = {
    1: LEGACY_V1_MIGRATION_NAME,
    2: MIGRATION_NAME,
}


class MigrationError(RuntimeError):
    """A safe, operator-facing migration failure."""


class SchemaOutdatedError(MigrationError):
    """The existing database schema does not match the application models."""


class _SQLAlchemyConnectionAdapter:
    """Give a SQLAlchemy connection the small execute/fetch surface we need.

    Used only for read-only startup verification so schema checks work for
    both file-backed and in-memory SQLite engines.
    """

    def __init__(self, connection):
        self._connection = connection

    def execute(self, sql: str, params: tuple = ()):
        if params:
            return self._connection.exec_driver_sql(sql, tuple(params))
        return self._connection.exec_driver_sql(sql)


def _load_metadata():
    """Load SQLAlchemy metadata lazily so CLI startup can control side effects."""
    from . import models  # noqa: F401  (registers all model tables)
    from .database import Base

    return Base.metadata


def _sqlite_dialect():
    from sqlalchemy.dialects.sqlite import dialect

    return dialect()


def _quote_identifier(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _connect_readonly(path: Path) -> sqlite3.Connection:
    # mode=ro guarantees dry-run/verification never creates journals or writes.
    return sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True, timeout=30)


def _quick_check(conn) -> str:
    rows = conn.execute("PRAGMA quick_check").fetchall()
    return "\n".join(str(row[0]) for row in rows) if rows else ""


def _existing_tables(conn) -> set[str]:
    rows = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
    ).fetchall()
    return {str(row[0]) for row in rows}


def _table_info(conn, table: str) -> list[tuple]:
    return list(conn.execute(f"PRAGMA table_info({_quote_identifier(table)})").fetchall())


def _table_columns(conn, table: str) -> set[str]:
    return {str(row[1]) for row in _table_info(conn, table)}


def _actual_indexes(conn, table: str) -> dict[str, tuple[tuple[str, ...], bool]]:
    """Return non-auto SQLite indexes as {name: (ordered columns, unique)}."""
    rows = conn.execute(f"PRAGMA index_list({_quote_identifier(table)})").fetchall()
    indexes: dict[str, tuple[tuple[str, ...], bool]] = {}
    for row in rows:
        name = str(row[1])
        if name.startswith("sqlite_autoindex_"):
            continue
        unique = bool(row[2])
        col_rows = conn.execute(f"PRAGMA index_info({_quote_identifier(name)})").fetchall()
        columns = tuple(str(item[2]) for item in col_rows if item[2] is not None)
        indexes[name] = (columns, unique)
    return indexes


def _expected_indexes(table) -> dict[str, tuple[tuple[str, ...], bool, Any]]:
    indexes: dict[str, tuple[tuple[str, ...], bool, Any]] = {}
    for index in table.indexes:
        if not index.name:
            continue
        indexes[str(index.name)] = (
            tuple(str(column.name) for column in index.columns),
            bool(index.unique),
            index,
        )
    return indexes


def _is_legacy_additive_index(table_name: str, index) -> bool:
    """True for indexes on columns that old schemas added without the index."""
    additive = _ADDITIVE_COLUMN_MAP.get(table_name, {})
    columns = [str(column.name) for column in index.columns]
    return bool(columns) and all(column in additive for column in columns)


def _normalize_default(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    if text.upper() == "NULL":
        return None
    if len(text) >= 2 and text[0] == text[-1] and text[0] in {"'", '"'}:
        text = text[1:-1]
    return text


def _model_server_default(column) -> str | None:
    if column.server_default is None:
        return None
    arg = getattr(column.server_default, "arg", column.server_default)
    return _normalize_default(arg)


def _compiled_column_type(column) -> str:
    return str(column.type.compile(dialect=_sqlite_dialect())).strip().upper()


def _schema_state(conn) -> dict[str, Any]:
    """Read and validate migration metadata without changing the database."""
    tables = _existing_tables(conn)
    user_tables = tables - {"schema_migrations"}
    raw_version = conn.execute("PRAGMA user_version").fetchone()
    user_version = int(raw_version[0]) if raw_version is not None else 0
    has_migrations = "schema_migrations" in tables

    if has_migrations:
        migration_columns = _table_columns(conn, "schema_migrations")
        expected_migration_columns = {"version", "name", "applied_at", "backup_sha256"}
        if migration_columns != expected_migration_columns:
            raise MigrationError(
                "incompatible schema_migrations table columns: "
                + ", ".join(sorted(migration_columns))
            )
        rows = conn.execute(
            "SELECT version, name FROM schema_migrations ORDER BY version"
        ).fetchall()
        if not rows:
            raise MigrationError(
                "partially initialized schema_migrations table has no version rows"
            )
        history: list[tuple[int, str]] = []
        for row in rows:
            try:
                row_version = int(row[0])
            except (TypeError, ValueError) as exc:
                raise MigrationError("schema_migrations contains a non-integer version") from exc
            history.append((row_version, str(row[1])))
        versions = [row_version for row_version, _name in history]
        if len(set(versions)) != len(versions):
            raise MigrationError("schema_migrations contains duplicate versions")
        newest = max(versions)
        if newest > SCHEMA_VERSION:
            raise MigrationError(
                f"database schema version {newest} is newer than supported version {SCHEMA_VERSION}"
            )
        supported_histories = {
            ((1, LEGACY_V1_MIGRATION_NAME),): 1,
            ((2, MIGRATION_NAME),): 2,
            ((1, LEGACY_V1_MIGRATION_NAME), (2, MIGRATION_NAME)): 2,
        }
        history_key = tuple(history)
        if history_key not in supported_histories:
            readable = ", ".join(f"{v}:{name}" for v, name in history)
            raise MigrationError(
                "incompatible schema_migrations history: " + readable
            )
        version = supported_histories[history_key]
        if user_version != version:
            raise MigrationError(
                "inconsistent/partially migrated schema metadata: schema_migrations "
                f"reports version {version} but PRAGMA user_version is {user_version}"
            )
        state_label = f"version_{version}"
    else:
        if user_version != 0:
            raise MigrationError(
                "incompatible database: PRAGMA user_version is "
                f"{user_version} but schema_migrations is missing"
            )
        version = None
        state_label = "unversioned_legacy"

    return {
        "tables": tables,
        "user_tables": user_tables,
        "has_schema_migrations": has_migrations,
        "user_version": user_version,
        "version": version,
        "state_label": state_label,
    }


def _auth_rate_limits_issues(conn, table) -> list[str]:
    """Validate the schema-v2 limiter table structure, indexes and constraints."""
    issues: list[str] = []
    info = _table_info(conn, table.name)
    expected_columns = [column.name for column in table.columns]
    actual_columns = [str(row[1]) for row in info]
    if actual_columns != expected_columns:
        issues.append(
            "columns are "
            + ", ".join(actual_columns)
            + "; expected "
            + ", ".join(expected_columns)
        )
        return issues

    by_name = {str(row[1]): row for row in info}
    for column in table.columns:
        row = by_name[column.name]
        actual_type = str(row[2]).strip().upper()
        expected_type = _compiled_column_type(column)
        if actual_type != expected_type:
            issues.append(
                f"{column.name} type is {actual_type}; expected {expected_type}"
            )
        expected_notnull = 0 if column.nullable else 1
        actual_notnull = int(row[3])
        if actual_notnull != expected_notnull:
            issues.append(
                f"{column.name} NOT NULL is {actual_notnull}; expected {expected_notnull}"
            )
        expected_pk = 1 if column.primary_key else 0
        actual_pk = int(row[5])
        if actual_pk != expected_pk:
            issues.append(
                f"{column.name} primary-key flag is {actual_pk}; expected {expected_pk}"
            )
        actual_default = _normalize_default(row[4])
        expected_default = _model_server_default(column)
        if actual_default != expected_default:
            issues.append(
                f"{column.name} default is {row[4]!r}; expected {expected_default!r}"
            )

    foreign_keys = conn.execute(
        f"PRAGMA foreign_key_list({_quote_identifier(table.name)})"
    ).fetchall()
    if foreign_keys:
        issues.append("unexpected foreign keys on auth_rate_limits")

    expected_indexes = {
        name: (columns, unique)
        for name, (columns, unique, _index) in _expected_indexes(table).items()
    }
    actual_indexes = _actual_indexes(conn, table.name)
    if actual_indexes != expected_indexes:
        issues.append(
            "indexes are "
            + repr(actual_indexes)
            + "; expected "
            + repr(expected_indexes)
        )
    return issues


def _startup_detail(plan: dict[str, Any]) -> str:
    detail_parts: list[str] = []
    if plan.get("missing_tables"):
        detail_parts.append("missing tables: " + ", ".join(plan["missing_tables"]))
    if plan.get("missing_columns"):
        detail_parts.append("missing columns: " + ", ".join(plan["missing_columns"]))
    if plan.get("missing_indexes"):
        detail_parts.append("missing indexes: " + ", ".join(plan["missing_indexes"]))
    if plan.get("schema_version_before") != SCHEMA_VERSION:
        detail_parts.append(
            f"schema version {plan.get('schema_version_before')!r}, expected {SCHEMA_VERSION}"
        )
    return "; ".join(detail_parts)


def _plan(conn, metadata=None) -> dict[str, Any]:
    metadata = metadata or _load_metadata()
    state = _schema_state(conn)
    version: int | None = state["version"]
    tables: set[str] = state["tables"]
    user_tables: set[str] = state["user_tables"]
    model_tables = {table.name: table for table in metadata.sorted_tables}

    extra_tables = sorted(user_tables - set(model_tables))
    if extra_tables:
        raise MigrationError(
            "incompatible schema: unexpected tables present: " + ", ".join(extra_tables)
        )

    missing_tables = sorted(set(model_tables) - user_tables)
    if version == SCHEMA_VERSION:
        if missing_tables:
            raise MigrationError(
                "partially migrated or inconsistent schema version 2: missing tables: "
                + ", ".join(missing_tables)
            )
    else:
        unsupported_missing = sorted(set(missing_tables) - LEGACY_MISSING_TABLES)
        if unsupported_missing:
            raise MigrationError(
                "unsupported legacy schema: missing required tables: "
                + ", ".join(unsupported_missing)
            )
        if "auth_rate_limits" in tables:
            raise MigrationError(
                "partially migrated database: auth_rate_limits already exists before "
                "schema version 2 was recorded; restore the pre-migration backup or "
                "inspect manually"
            )

    missing_columns: list[str] = []
    missing_columns_ddl: list[str] = []
    missing_indexes: list[str] = []
    missing_indexes_ddl: list[str] = []
    preserved_extra_columns: list[str] = []

    for table in metadata.sorted_tables:
        if table.name not in user_tables:
            continue
        table_model_columns = {column.name: column for column in table.columns}
        info = _table_info(conn, table.name)
        actual_by_name = {str(row[1]): row for row in info}

        extra_unknown = [
            name for name in actual_by_name
            if name not in table_model_columns and (table.name, name) not in LEGACY_EXTRA_COLUMNS
        ]
        if extra_unknown:
            raise MigrationError(
                "incompatible schema: unexpected columns present in "
                f"{table.name}: " + ", ".join(sorted(extra_unknown))
            )
        for name in actual_by_name:
            if name not in table_model_columns and (table.name, name) in LEGACY_EXTRA_COLUMNS:
                preserved_extra_columns.append(f"{table.name}.{name}")

        additive = _ADDITIVE_COLUMN_MAP.get(table.name, {})
        for column in table.columns:
            row = actual_by_name.get(column.name)
            if row is None:
                if version == SCHEMA_VERSION:
                    raise MigrationError(
                        "partially migrated or inconsistent schema version 2: "
                        f"missing column {table.name}.{column.name}"
                    )
                if column.name not in additive:
                    raise MigrationError(
                        "unsupported schema drift: missing column "
                        f"{table.name}.{column.name} is not a known additive migration"
                    )
                missing_columns.append(f"{table.name}.{column.name}")
                missing_columns_ddl.append(additive[column.name])
                continue

            # Existing columns must have compatible basic SQLite structure.
            actual_type = str(row[2]).strip().upper()
            expected_type = _compiled_column_type(column)
            if actual_type != expected_type:
                raise MigrationError(
                    f"incompatible column type for {table.name}.{column.name}: "
                    f"{actual_type} != {expected_type}"
                )
            expected_notnull = 0 if column.nullable else 1
            if int(row[3]) != expected_notnull:
                raise MigrationError(
                    f"incompatible NOT NULL constraint for {table.name}.{column.name}"
                )
            expected_pk = 1 if column.primary_key else 0
            if int(row[5]) != expected_pk:
                raise MigrationError(
                    f"incompatible primary-key definition for {table.name}.{column.name}"
                )

        actual_indexes = _actual_indexes(conn, table.name)
        expected_indexes = _expected_indexes(table)
        for index_name, (columns, unique, index_obj) in expected_indexes.items():
            if index_name in actual_indexes:
                if actual_indexes[index_name] != (columns, unique):
                    raise MigrationError(
                        f"incompatible index definition for {table.name}.{index_name}"
                    )
                continue
            if version == SCHEMA_VERSION:
                raise MigrationError(
                    "partially migrated or inconsistent schema version 2: "
                    f"missing index {table.name}.{index_name}"
                )
            if _is_legacy_additive_index(table.name, index_obj):
                missing_indexes.append(f"{table.name}.{index_name}")
                missing_indexes_ddl.append(_create_index_ddl(index_obj))
                continue
            raise MigrationError(
                f"incompatible schema: missing required index {table.name}.{index_name}"
            )

        if table.name == "auth_rate_limits":
            issues = _auth_rate_limits_issues(conn, table)
            if issues:
                raise MigrationError(
                    "partially migrated or incompatible auth_rate_limits table: "
                    + "; ".join(issues)
                )

    pending_version = version != SCHEMA_VERSION
    return {
        "schema_version_before": version,
        "schema_version_target": SCHEMA_VERSION,
        "schema_state": state["state_label"],
        "missing_tables": missing_tables,
        "missing_columns": missing_columns,
        "missing_columns_ddl": missing_columns_ddl,
        "missing_indexes": missing_indexes,
        "missing_indexes_ddl": missing_indexes_ddl,
        "unknown_missing_columns": [],
        "preserved_extra_columns": sorted(preserved_extra_columns),
        "pending_version_update": pending_version,
        "has_changes": bool(
            missing_tables or missing_columns or missing_indexes or pending_version
        ),
    }


def _create_table_ddl(table) -> str:
    from sqlalchemy.schema import CreateTable

    ddl = str(CreateTable(table).compile(dialect=_sqlite_dialect())).strip()
    return ddl.rstrip(";")


def _create_index_ddl(index) -> str:
    from sqlalchemy.schema import CreateIndex

    try:
        statement = CreateIndex(index, if_not_exists=True)
    except TypeError:  # pragma: no cover - older SQLAlchemy fallback
        statement = CreateIndex(index)
    ddl = str(statement.compile(dialect=_sqlite_dialect())).strip()
    return ddl.rstrip(";")


def _create_table_statements(metadata, table_names: list[str]) -> list[str]:
    wanted = set(table_names)
    statements: list[str] = []
    for table in metadata.sorted_tables:
        if table.name not in wanted:
            continue
        statements.append(_create_table_ddl(table))
        for index in sorted(table.indexes, key=lambda item: item.name or ""):
            statements.append(_create_index_ddl(index))
    return statements


def _build_operations(metadata, plan: dict[str, Any]) -> list[tuple[str, str, str]]:
    tables = {table.name: table for table in metadata.sorted_tables}
    operations: list[tuple[str, str, str]] = []
    for table_name in plan["missing_tables"]:
        table = tables[table_name]
        operations.append(("table", table_name, _create_table_ddl(table)))
        for index in sorted(table.indexes, key=lambda item: item.name or ""):
            operations.append((
                "index",
                f"{table.name}.{index.name}",
                _create_index_ddl(index),
            ))
    for table_column, ddl in zip(plan["missing_columns"], plan["missing_columns_ddl"]):
        operations.append(("column", table_column, ddl))
    for table_index, ddl in zip(plan["missing_indexes"], plan["missing_indexes_ddl"]):
        operations.append(("index", table_index, ddl))
    return operations


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _sqlite_copy(source: Path, destination: Path) -> None:
    src = _connect_readonly(source)
    dst = sqlite3.connect(str(destination))
    try:
        src.backup(dst)
        dst.commit()
    finally:
        dst.close()
        src.close()


def _table_row_counts(conn) -> dict[str, int]:
    counts: dict[str, int] = {}
    for table in sorted(_existing_tables(conn)):
        row = conn.execute(
            f"SELECT COUNT(*) FROM {_quote_identifier(table)}"
        ).fetchone()
        counts[table] = int(row[0]) if row else 0
    return counts


def _verify_snapshot_matches(source_conn, snapshot_path: Path) -> None:
    verify_conn = _connect_readonly(snapshot_path)
    try:
        if _quick_check(verify_conn) != "ok":
            raise MigrationError("pre-migration snapshot failed PRAGMA quick_check")
        if _table_row_counts(source_conn) != _table_row_counts(verify_conn):
            raise MigrationError("pre-migration snapshot row counts do not match source")
        source_user_version = int(source_conn.execute("PRAGMA user_version").fetchone()[0])
        snapshot_user_version = int(verify_conn.execute("PRAGMA user_version").fetchone()[0])
        if source_user_version != snapshot_user_version:
            raise MigrationError("pre-migration snapshot PRAGMA user_version mismatch")
    finally:
        verify_conn.close()


def _make_snapshot(
    db_path: Path,
    backup_dir: Path | None,
    *,
    source_conn=None,
) -> tuple[Path, str]:
    raw_target = backup_dir.expanduser() if backup_dir is not None else (db_path.parent / "migration-backups")
    if raw_target.is_symlink():
        raise MigrationError("backup directory must not be a symlink")
    target_dir = raw_target.resolve()
    if target_dir.exists() and not target_dir.is_dir():
        raise MigrationError(f"backup directory path is not a directory: {target_dir}")
    try:
        target_dir.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise MigrationError(f"cannot create backup directory {target_dir}: {exc}") from exc

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    backup_path = target_dir / f"{db_path.stem}.pre-migrate-{stamp}-{uuid.uuid4().hex[:8]}.bak"
    tmp_path = backup_path.with_name("." + backup_path.name + ".tmp")
    try:
        _sqlite_copy(db_path, tmp_path)
        if source_conn is not None:
            _verify_snapshot_matches(source_conn, tmp_path)
        else:
            check = _connect_readonly(tmp_path)
            try:
                if _quick_check(check) != "ok":
                    raise MigrationError("pre-migration snapshot failed PRAGMA quick_check")
            finally:
                check.close()
        os.replace(tmp_path, backup_path)
        try:
            os.chmod(backup_path, 0o600)
        except OSError:
            pass
        return backup_path, _sha256_file(backup_path)
    finally:
        try:
            tmp_path.unlink()
        except OSError:
            pass


def _acquire_lock(db_path: Path):
    lock_path = db_path.with_name(db_path.name + ".migrate.lock")
    try:
        fd = os.open(str(lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError as exc:
        raise MigrationError(
            f"another migration appears to be running (lock: {lock_path}); "
            "verify no migration process is active before removing a stale lock"
        ) from exc
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(
                f"pid={os.getpid()} started={datetime.now(timezone.utc).isoformat()}\n"
            )
    except Exception:
        try:
            lock_path.unlink()
        except OSError:
            pass
        raise
    return lock_path


def _raw_unresolved(path_value: str | Path) -> Path:
    raw = Path(path_value).expanduser()
    if raw.is_symlink():
        raise MigrationError("database file must not be a symlink")
    return raw


def migrate_database(
    db_path: str | Path,
    *,
    apply: bool = False,
    backup_dir: str | Path | None = None,
    fault_after: int | None = None,
) -> dict[str, Any]:
    """Plan or apply additive migrations to an explicit SQLite database.

    ``apply=False`` is a read-only dry run. ``apply=True`` acquires a migration
    lock, runs in one ``BEGIN IMMEDIATE`` transaction, creates and verifies a
    complete SQLite online-backup snapshot before structural changes, then
    verifies the resulting schema before commit. ``fault_after`` exists solely
    for isolated rollback tests.
    """
    path = _raw_unresolved(db_path).resolve()
    if not path.is_file():
        raise MigrationError(f"database file not found: {path}")
    metadata = _load_metadata()

    if not apply:
        conn = _connect_readonly(path)
        try:
            if _quick_check(conn) != "ok":
                raise MigrationError("database failed PRAGMA quick_check")
            if not _existing_tables(conn):
                raise MigrationError(
                    "database has no ChatApp tables; refusing to guess a schema"
                )
            plan = _plan(conn, metadata)
        finally:
            conn.close()
        return {"applied": False, "dry_run": True, "database": str(path), **plan}

    lock_path = _acquire_lock(path)
    conn = sqlite3.connect(str(path), isolation_level=None, timeout=30)
    backup_path: Path | None = None
    try:
        conn.execute("PRAGMA busy_timeout = 30000")
        conn.execute("BEGIN IMMEDIATE")
        try:
            if _quick_check(conn) != "ok":
                raise MigrationError("database failed PRAGMA quick_check")
            if not _existing_tables(conn):
                raise MigrationError(
                    "database has no ChatApp tables; refusing to guess a schema"
                )
            plan = _plan(conn, metadata)
            if not plan["has_changes"]:
                conn.execute("ROLLBACK")
                return {
                    "applied": False,
                    "dry_run": False,
                    "database": str(path),
                    "backup": None,
                    "backup_sha256": "",
                    **plan,
                }

            operations = _build_operations(metadata, plan)
            if fault_after is not None and not operations:
                raise MigrationError("fault injection requested but no operations planned")

            # The write transaction is already open (RESERVED lock), so the
            # snapshot sees the exact pre-migration committed state and no
            # other writer can change the database during backup or DDL.
            backup_path, backup_sha = _make_snapshot(
                path,
                Path(backup_dir) if backup_dir is not None else None,
                source_conn=conn,
            )

            conn.execute(SCHEMA_MIGRATIONS_DDL)
            applied_ops = 0
            if fault_after is not None and fault_after <= 0:
                raise RuntimeError("injected migration fault (test only)")
            for _kind, _label, ddl in operations:
                conn.execute(ddl)
                applied_ops += 1
                if fault_after is not None and applied_ops >= fault_after:
                    raise RuntimeError("injected migration fault (test only)")

            now = datetime.now(timezone.utc).isoformat(timespec="seconds")
            conn.execute(
                "INSERT INTO schema_migrations(version, name, applied_at, backup_sha256) "
                "VALUES (?, ?, ?, ?)",
                (SCHEMA_VERSION, MIGRATION_NAME, now, backup_sha),
            )
            conn.execute(f"PRAGMA user_version = {int(SCHEMA_VERSION)}")

            # Verify the complete target schema inside the transaction before
            # committing. Any failure here rolls back every DDL/data change.
            verified_plan = _plan(conn, metadata)
            if verified_plan["has_changes"] or verified_plan["unknown_missing_columns"]:
                raise RuntimeError("post-migration schema verification failed")
            if _quick_check(conn) != "ok":
                raise RuntimeError("post-migration PRAGMA quick_check failed")
            conn.execute("COMMIT")
        except Exception as exc:
            try:
                conn.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            if backup_path is not None:
                raise MigrationError(
                    f"migration failed and was rolled back: {type(exc).__name__}: {exc}; "
                    f"pre-migration snapshot retained at {backup_path}"
                ) from exc
            if isinstance(exc, MigrationError):
                raise
            raise MigrationError(
                f"migration failed and was rolled back: {type(exc).__name__}: {exc}"
            ) from exc

        return {
            "applied": True,
            "dry_run": False,
            "database": str(path),
            "backup": str(backup_path),
            "backup_sha256": backup_sha,
            "operations_applied": applied_ops,
            "schema_version_after": SCHEMA_VERSION,
            **plan,
        }
    finally:
        conn.close()
        try:
            lock_path.unlink()
        except OSError:
            pass


def create_fresh_schema(engine) -> None:
    """Create every table/index on a brand-new database and record its version."""
    metadata = _load_metadata()
    from sqlalchemy import text

    metadata.create_all(bind=engine)
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with engine.begin() as conn:
        conn.exec_driver_sql(SCHEMA_MIGRATIONS_DDL)
        conn.execute(
            text(
                "INSERT OR IGNORE INTO schema_migrations(version, name, applied_at, backup_sha256) "
                "VALUES (:v, :n, :a, '')"
            ),
            {"v": SCHEMA_VERSION, "n": MIGRATION_NAME, "a": now},
        )
        conn.exec_driver_sql(f"PRAGMA user_version = {int(SCHEMA_VERSION)}")


def _schema_outdated_error(detail: str) -> SchemaOutdatedError:
    return SchemaOutdatedError(
        "Database schema is outdated or unversioned; startup aborted without modifying it. "
        + detail
        + ". Stop ChatApp, run the dry run, then apply the explicit migration: "
        "python -m app.db_migrate --db <path-to-chat.db> "
        "[--apply --backup-dir <private-dir>]"
    )


def verify_current_schema(engine) -> None:
    """Raise SchemaOutdatedError if a non-empty database is not valid version 2.

    This function performs read-only queries only. It never creates, alters or
    stamps tables/indexes.
    """
    metadata = _load_metadata()
    try:
        with engine.connect() as sa_conn:
            adapter = _SQLAlchemyConnectionAdapter(sa_conn)
            tables = _existing_tables(adapter)
            if not tables:
                raise _schema_outdated_error("database has no tables")
            plan = _plan(adapter, metadata)
    except MigrationError as exc:
        if isinstance(exc, SchemaOutdatedError):
            raise
        raise _schema_outdated_error(str(exc)) from exc

    if plan["has_changes"] or plan["schema_version_before"] != SCHEMA_VERSION:
        detail = _startup_detail(plan) or "schema does not match the current models"
        raise _schema_outdated_error(detail)


def ensure_schema_for_startup(engine) -> None:
    """Create a fresh empty schema, otherwise verify without mutating it."""
    metadata = _load_metadata()
    with engine.connect() as sa_conn:
        adapter = _SQLAlchemyConnectionAdapter(sa_conn)
        tables = _existing_tables(adapter)
    if not tables:
        create_fresh_schema(engine)
        return
    verify_current_schema(engine)


def restore_backup(backup_path: str | Path, output_path: str | Path) -> Path:
    """Restore a SQLite snapshot to a NEW path; never overwrite anything."""
    raw_source = Path(backup_path).expanduser()
    if raw_source.is_symlink():
        raise MigrationError("backup file must not be a symlink")
    source = raw_source.resolve()
    raw_destination = Path(output_path).expanduser()
    if raw_destination.is_symlink():
        raise MigrationError(f"refusing to overwrite existing output path: {raw_destination}")
    destination = raw_destination.resolve()
    if not source.is_file():
        raise MigrationError(f"backup file not found: {source}")
    if destination.exists():
        raise MigrationError(f"refusing to overwrite existing output path: {destination}")
    try:
        destination.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise MigrationError(f"cannot create restore output directory: {exc}") from exc
    tmp_path = destination.with_name("." + destination.name + f".restore-{uuid.uuid4().hex[:8]}.tmp")
    try:
        _sqlite_copy(source, tmp_path)
        check = _connect_readonly(tmp_path)
        try:
            if _quick_check(check) != "ok":
                raise MigrationError("restored database failed PRAGMA quick_check")
        finally:
            check.close()
        if destination.exists():
            raise MigrationError(f"refusing to overwrite existing output path: {destination}")
        os.replace(tmp_path, destination)
        try:
            os.chmod(destination, 0o600)
        except OSError:
            pass
        return destination
    finally:
        try:
            tmp_path.unlink()
        except OSError:
            pass


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Plan/apply additive ChatApp SQLite migrations, or restore a snapshot to a new path."
    )
    parser.add_argument("--db", type=Path, default=None, help="explicit path to the SQLite database")
    parser.add_argument("--apply", action="store_true", help="apply pending changes (default is dry run)")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="inspect without modifying the database (default unless --apply is given)",
    )
    parser.add_argument("--backup-dir", type=Path, default=None,
                        help="directory for the pre-migration snapshot (never deleted)")
    parser.add_argument("--restore-backup", type=Path, default=None,
                        help="restore this snapshot to --output (refuses to overwrite)")
    parser.add_argument("--output", type=Path, default=None,
                        help="new output database path for --restore-backup")
    args = parser.parse_args(argv)

    try:
        if args.restore_backup is not None:
            if args.output is None:
                parser.error("--restore-backup requires --output")
            restored = restore_backup(args.restore_backup, args.output)
            print(json.dumps({"restored": True, "output": str(restored)}, indent=2))
            return 0
        if args.apply and args.dry_run:
            parser.error("--apply and --dry-run are mutually exclusive")
        if args.db is None:
            parser.error("--db is required (no default database path is used)")
        result = migrate_database(
            args.db,
            apply=bool(args.apply),
            backup_dir=args.backup_dir,
        )
        print(json.dumps(result, indent=2, default=str))
        return 0
    except MigrationError as exc:
        print(f"migration error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
