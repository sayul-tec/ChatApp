"""Database migration regression tests.

SAFETY: every test creates and mutates only temporary SQLite databases under
pytest's tmp_path. The live chat.db, production backups, accounts, uploads and
credentials are never opened, read or modified.
"""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import subprocess
import sys
import uuid
from datetime import timedelta
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

BASE = Path(__file__).resolve().parent.parent
ROOT = BASE.parent
sys.path.insert(0, str(BASE))
sys.path.insert(0, str(ROOT))

os.environ.setdefault("CHATAPP_SECRET", "database-migration-test-secret-never-use-in-production")
os.environ.setdefault("CHATAPP_DATABASE_URL", "sqlite:///:memory:")

db_migrate = None
models = None


@pytest.fixture(autouse=True)
def _load_app_modules():
    """Import app modules at test runtime, not before other test modules set env.

    Several legacy test files configure ``CHATAPP_SECRET``/``CHATAPP_DATABASE_URL``
    during collection. Importing the application here at collection time would
    freeze config values too early and make subprocess workers disagree with the
    in-process limiter keys. Per-test lazy import keeps all modules on one env.
    """
    global db_migrate, models
    from app import db_migrate as _db_migrate
    from app import models as _models

    db_migrate = _db_migrate
    models = _models


def _engine(path: Path):
    return create_engine(
        "sqlite:///" + path.as_posix(),
        connect_args={"check_same_thread": False},
    )


def _connect_ro(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _all_rows(path: Path) -> dict[str, list[tuple]]:
    conn = _connect_ro(path)
    try:
        tables = [
            str(row[0])
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' "
                "AND name NOT LIKE 'sqlite_%' ORDER BY name"
            ).fetchall()
        ]
        snapshot: dict[str, list[tuple]] = {}
        for table in tables:
            quoted = '"' + table.replace('"', '""') + '"'
            snapshot[table] = conn.execute(
                f"SELECT * FROM {quoted} ORDER BY rowid"
            ).fetchall()
        return snapshot
    finally:
        conn.close()


def _table_names(path: Path) -> set[str]:
    conn = _connect_ro(path)
    try:
        return {
            str(row[0])
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' "
                "AND name NOT LIKE 'sqlite_%'"
            ).fetchall()
        }
    finally:
        conn.close()


def _seed_rich_legacy_data(engine) -> None:
    """Seed representative data across accounts, chat, permissions and E2EE."""
    tag = uuid.uuid4().hex[:10]
    now = models.utcnow()
    with Session(engine) as db:
        alice = models.User(
            username=f"alice_{tag}",
            email=f"alice_{tag}@example.com",
            password_hash="PASSWORD-HASH-CANARY-" + tag,
            token_version=11,
            totp_secret="TOTP-SECRET-CANARY-" + tag,
            totp_enabled=True,
            backup_codes='["BACKUP-CODE-CANARY"]',
            notification_prefs='{"migration_canary":true}',
            ipv4="198.51.100.20",
            ip_source="server",
        )
        bob = models.User(
            username=f"bob_{tag}",
            email=f"bob_{tag}@example.com",
            password_hash="PASSWORD-HASH-CANARY-" + tag,
            token_version=3,
        )
        db.add_all([alice, bob])
        db.flush()

        auth_session = models.AuthSession(
            id=uuid.uuid4().hex,
            user_id=alice.id,
            token_version=11,
            expires_at=now + timedelta(days=1),
        )
        db.add(auth_session)
        db.flush()
        db.add_all([
            models.RefreshToken(
                id=uuid.uuid4().hex + uuid.uuid4().hex,
                session_id=auth_session.id,
                user_id=alice.id,
                expires_at=now + timedelta(days=7),
            ),
            models.WebSocketTicket(
                id=uuid.uuid4().hex,
                ticket_hash="ticket-hash-" + uuid.uuid4().hex[:20],
                user_id=alice.id,
                session_id=auth_session.id,
                expires_at=now + timedelta(minutes=5),
            ),
        ])

        server = models.Server(
            id=uuid.uuid4().hex,
            name="Legacy server",
            owner_id=alice.id,
            invite_code=tag[:8],
        )
        db.add(server)
        db.flush()
        db.add(models.ServerMember(
            id=uuid.uuid4().hex,
            server_id=server.id,
            user_id=bob.id,
            role="admin",
            muted_until=now + timedelta(hours=1),
            mute_reason="canary mute",
            muted_by=alice.id,
        ))
        role = models.Role(
            id=uuid.uuid4().hex,
            name=f"role_{tag}",
            color="#00e0ff",
            permissions='["view_admin","manage_users"]',
            created_by=alice.id,
        )
        db.add(role)
        db.flush()
        db.add(models.UserRole(
            id=uuid.uuid4().hex,
            user_id=bob.id,
            role_id=role.id,
            granted_by=alice.id,
        ))
        channel = models.Channel(
            id=uuid.uuid4().hex,
            server_id=server.id,
            name="general",
        )
        db.add(channel)

        dm = models.DM(id=uuid.uuid4().hex)
        db.add(dm)
        db.flush()
        db.add_all([
            models.DMParticipant(id=uuid.uuid4().hex, dm_id=dm.id, user_id=alice.id),
            models.DMParticipant(id=uuid.uuid4().hex, dm_id=dm.id, user_id=bob.id),
        ])

        legacy_message = models.Message(
            id=uuid.uuid4().hex,
            dm_id=dm.id,
            author_id=alice.id,
            content="LEGACY-PLAINTEXT-CANARY-" + tag,
            protocol_version=0,
        )
        encrypted_message = models.Message(
            id=uuid.uuid4().hex,
            dm_id=dm.id,
            author_id=alice.id,
            content="",
            protocol_version=1,
            sender_device_id="dev-alice-000001",
            e2ee_sent_at="2026-12-28T00:00:00.000Z",
        )
        db.add_all([legacy_message, encrypted_message])
        db.flush()

        device = models.E2EEDevice(
            id=uuid.uuid4().hex,
            user_id=alice.id,
            device_id="dev-alice-000001",
            identity_key="IDENTITY-CANARY-" + tag,
            signing_key="SIGNING-CANARY-" + tag,
            device_signature="DEVICE-SIG-CANARY-" + tag,
            device_name="Alice legacy device",
        )
        db.add(device)
        db.flush()
        db.add_all([
            models.E2EEDeviceSession(
                id=uuid.uuid4().hex,
                device_pk=device.id,
                session_id=auth_session.id,
            ),
            models.E2EEOneTimeKey(
                id=uuid.uuid4().hex,
                device_pk=device.id,
                key_id="key-" + tag,
                public_key="PUBLIC-KEY-CANARY-" + tag,
                signature="OTK-SIG-CANARY-" + tag,
            ),
            models.E2EEMessageEnvelope(
                id=uuid.uuid4().hex,
                message_id=encrypted_message.id,
                recipient_user_id=bob.id,
                recipient_device_id="dev-bob-000001",
                sender_user_id=alice.id,
                sender_device_id="dev-alice-000001",
                protocol="olm_v1",
                envelope_type=0,
                ciphertext="OLM-CIPHERTEXT-CANARY-" + tag,
                signature="ENVELOPE-SIG-CANARY-" + tag,
            ),
            models.Attachment(
                id=uuid.uuid4().hex,
                message_id=legacy_message.id,
                filename="secret.bin",
                url="/uploads/secret.bin",
                size=27,
                content_type="application/octet-stream",
                duration=12.5,
            ),
            models.Notification(
                id=uuid.uuid4().hex,
                user_id=bob.id,
                type="message",
                title="Legacy notification",
                body="notification-canary-" + tag,
                data='{"canary":true}',
            ),
            models.TrustedDevice(
                id=uuid.uuid4().hex,
                user_id=alice.id,
                token_hash="trusted-token-hash-" + tag,
                name="Alice laptop",
                expires_at=now + timedelta(days=30),
            ),
            models.PasswordResetCode(
                id=uuid.uuid4().hex,
                user_id=bob.id,
                code_hash="reset-hash-canary-" + tag,
                token_version=3,
                expires_at=now + timedelta(minutes=10),
            ),
            models.LoginCode(
                id=uuid.uuid4().hex,
                user_id=bob.id,
                code_hash="login-hash-canary-" + tag,
                token_version=3,
                created_by=alice.id,
                created_by_username=alice.username,
                expires_at=now + timedelta(minutes=10),
            ),
            models.AppSetting(
                key=f"canary_{tag}",
                value="setting-canary-" + tag,
                updated_at=now,
            ),
            models.CutsceneTemplate(
                id=uuid.uuid4().hex,
                name=f"cutscene_{tag}",
                html="<p>cutscene-canary</p>",
                css="p{color:red}",
                builtin=False,
            ),
        ])
        db.commit()


def _make_realistic_unversioned_legacy(path: Path) -> None:
    """Reproduce the observed pre-v2 shape: full tables, no metadata/v2 table.

    Includes the two known legacy schema differences from the real database:
    extra ``cutscenes.scheduled_at`` column and missing indexes on the old
    ``channels.thread_root_id`` / ``messages.bot_id`` columns.
    """
    engine = _engine(path)
    try:
        db_migrate.create_fresh_schema(engine)
        _seed_rich_legacy_data(engine)
    finally:
        engine.dispose()

    conn = sqlite3.connect(str(path))
    try:
        conn.execute("PRAGMA foreign_keys=OFF")
        conn.execute("DROP TABLE auth_rate_limits")
        conn.execute("DROP TABLE schema_migrations")
        conn.execute("DROP INDEX IF EXISTS ix_channels_thread_root_id")
        conn.execute("DROP INDEX IF EXISTS ix_messages_bot_id")
        conn.execute("ALTER TABLE cutscenes ADD COLUMN scheduled_at DATETIME")
        conn.execute(
            "INSERT INTO cutscenes(id, template_name, title, message, status, created_at, scheduled_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                uuid.uuid4().hex,
                "legacy_canary_template",
                "Legacy cutscene",
                "cutscene-row-canary",
                "draft",
                "2026-01-01 00:00:00",
                "2026-01-02 03:04:05",
            ),
        )
        conn.execute("PRAGMA user_version = 0")
        conn.commit()
    finally:
        conn.close()


def _make_current(path: Path) -> None:
    engine = _engine(path)
    try:
        db_migrate.create_fresh_schema(engine)
    finally:
        engine.dispose()


def _assert_full_preservation(before: dict[str, list[tuple]], after: dict[str, list[tuple]]) -> None:
    assert set(after) - set(before) == {"auth_rate_limits", "schema_migrations"}
    for table, rows in before.items():
        assert after[table] == rows, f"existing table changed during migration: {table}"


def _assert_rejected_without_change(
    path: Path,
    backup_dir: Path,
    match: str,
    *,
    before_snapshot: dict[str, list[tuple]],
    check_startup: bool = False,
) -> None:
    with pytest.raises(db_migrate.MigrationError, match=match):
        db_migrate.migrate_database(path, apply=False)
    with pytest.raises(db_migrate.MigrationError, match=match):
        db_migrate.migrate_database(path, apply=True, backup_dir=backup_dir)
    assert _all_rows(path) == before_snapshot
    assert not backup_dir.exists()
    assert not Path(str(path) + ".migrate.lock").exists()
    if check_startup:
        engine = _engine(path)
        try:
            with pytest.raises(db_migrate.SchemaOutdatedError):
                db_migrate.verify_current_schema(engine)
        finally:
            engine.dispose()


# ---------------------------------------------------------------------------
# Real legacy shape: read-only dry run and safe v2 apply
# ---------------------------------------------------------------------------

def test_unversioned_realistic_legacy_dry_run_is_read_only_and_reports_plan(tmp_path):
    db_path = tmp_path / "legacy-chat.db"
    _make_realistic_unversioned_legacy(db_path)
    before_rows = _all_rows(db_path)
    before_hash = _sha256(db_path)
    expected_tables = _table_names(db_path)
    assert "auth_rate_limits" not in expected_tables
    assert "schema_migrations" not in expected_tables

    dry = db_migrate.migrate_database(db_path, apply=False)
    assert dry["applied"] is False and dry["dry_run"] is True
    assert dry["schema_version_before"] is None
    assert dry["schema_state"] == "unversioned_legacy"
    assert dry["missing_tables"] == ["auth_rate_limits"]
    assert dry["missing_columns"] == []
    assert dry["missing_indexes"] == [
        "channels.ix_channels_thread_root_id",
        "messages.ix_messages_bot_id",
    ]
    assert dry["preserved_extra_columns"] == ["cutscenes.scheduled_at"]
    assert dry["pending_version_update"] is True and dry["has_changes"] is True

    # Dry run must not write the database, stamp metadata, create backup/lock files
    # or alter any table structure.
    assert _sha256(db_path) == before_hash
    assert _all_rows(db_path) == before_rows
    assert _table_names(db_path) == expected_tables
    assert not Path(str(db_path) + ".migrate.lock").exists()
    assert not (tmp_path / "migration-backups").exists()
    assert not list(tmp_path.glob("*.bak"))

    # Explicit --dry-run CLI behaves the same way.
    env = {
        **os.environ,
        "CHATAPP_SECRET": "database-migration-test-secret-never-use-in-production",
        "CHATAPP_DATABASE_URL": "sqlite:///" + db_path.as_posix(),
    }
    cli = subprocess.run(
        [sys.executable, "-m", "app.db_migrate", "--db", str(db_path), "--dry-run"],
        cwd=str(BASE), env=env, capture_output=True, text=True, timeout=120,
    )
    assert cli.returncode == 0, cli.stderr + cli.stdout
    assert json.loads(cli.stdout)["dry_run"] is True
    assert _sha256(db_path) == before_hash
    assert not (tmp_path / "migration-backups").exists()


def test_unversioned_realistic_legacy_apply_builds_v2_table_preserves_all_rows_and_backup(tmp_path):
    db_path = tmp_path / "legacy-chat.db"
    _make_realistic_unversioned_legacy(db_path)
    before_rows = _all_rows(db_path)
    backup_dir = tmp_path / "verified-snapshots"

    applied = db_migrate.migrate_database(db_path, apply=True, backup_dir=backup_dir)
    assert applied["applied"] is True
    assert applied["dry_run"] is False
    assert applied["schema_version_before"] is None
    assert applied["schema_version_after"] == db_migrate.SCHEMA_VERSION
    assert applied["operations_applied"] == 5  # limiter table + 2 limiter indexes + 2 legacy indexes
    assert "auth_rate_limits" in applied["missing_tables"]

    snapshot = Path(applied["backup"])
    assert snapshot.is_file() and snapshot.parent == backup_dir.resolve()
    assert applied["backup_sha256"] == _sha256(snapshot)
    assert not Path(str(db_path) + ".migrate.lock").exists()

    # Snapshot is complete, pre-migration, and has no schema-v2 artifacts.
    snap_rows = _all_rows(snapshot)
    assert snap_rows == before_rows
    assert set(snap_rows) == set(before_rows)
    assert "auth_rate_limits" not in snap_rows and "schema_migrations" not in snap_rows
    conn = _connect_ro(snapshot)
    try:
        assert conn.execute("PRAGMA quick_check").fetchone()[0] == "ok"
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 0
    finally:
        conn.close()

    # Every pre-existing row (including passwords, permissions, messages,
    # settings, legacy plaintext, E2EE records and the extra legacy column)
    # is byte-for-byte equal in the migrated database.
    after_rows = _all_rows(db_path)
    _assert_full_preservation(before_rows, after_rows)
    assert any(
        "2026-01-02 03:04:05" in row
        for row in after_rows["cutscenes"]
    )

    # Verify auth_rate_limits columns, types, nullability, PK, defaults and indexes.
    conn = sqlite3.connect(str(db_path))
    try:
        assert conn.execute("PRAGMA quick_check").fetchone()[0] == "ok"
        assert conn.execute("PRAGMA user_version").fetchone()[0] == db_migrate.SCHEMA_VERSION
        migrations = conn.execute(
            "SELECT version, name, backup_sha256 FROM schema_migrations ORDER BY version"
        ).fetchall()
        assert [(row[0], row[1]) for row in migrations] == [(2, "auth_abuse_protection")]
        assert migrations[0][2] == applied["backup_sha256"]

        info = conn.execute('PRAGMA table_info("auth_rate_limits")').fetchall()
        assert [row[1] for row in info] == [
            "id", "action", "scope", "hits", "window_started_at",
            "blocked_until", "strike", "last_attempt_at", "expires_at",
        ]
        assert [(row[2], row[3], row[5]) for row in info] == [
            ("VARCHAR(64)", 1, 1),
            ("VARCHAR(48)", 1, 0),
            ("VARCHAR(16)", 1, 0),
            ("INTEGER", 1, 0),
            ("FLOAT", 1, 0),
            ("FLOAT", 1, 0),
            ("INTEGER", 1, 0),
            ("FLOAT", 1, 0),
            ("FLOAT", 1, 0),
        ]
        assert [row[4] for row in info] == [
            None, None, None, "'0'", "'0'", "'0'", "'0'", "'0'", "'0'",
        ]
        indexes = {}
        for row in conn.execute('PRAGMA index_list("auth_rate_limits")').fetchall():
            if str(row[1]).startswith("sqlite_autoindex_"):
                continue
            indexes[str(row[1])] = (
                [item[2] for item in conn.execute(f'PRAGMA index_info("{row[1]}")').fetchall()],
                bool(row[2]),
            )
        assert indexes == {
            "ix_auth_rate_limits_action": (["action"], False),
            "ix_auth_rate_limits_expires_at": (["expires_at"], False),
        }
        assert conn.execute('PRAGMA foreign_key_list("auth_rate_limits")').fetchall() == []
        index_names = {
            str(row[0])
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='index' AND tbl_name IN "
                "('auth_rate_limits','channels','messages')"
            ).fetchall()
        }
        assert {
            "ix_channels_thread_root_id",
            "ix_messages_bot_id",
            "ix_auth_rate_limits_action",
            "ix_auth_rate_limits_expires_at",
        }.issubset(index_names)
    finally:
        conn.close()

    # Shared limiter works against the migrated table.
    from app import auth_abuse
    limiter_engine = _engine(db_path)
    try:
        bucket = auth_abuse.Bucket(
            "migration_check", "account", "migration-subject",
            auth_abuse.LimitRule(2, 60, (30,)),
        )
        reservation = auth_abuse.begin_attempt(limiter_engine, [bucket], now=1000.0)
        auth_abuse.success_attempt(limiter_engine, reservation, now=1001.0)
        with limiter_engine.connect() as sa_conn:
            assert sa_conn.exec_driver_sql("SELECT COUNT(*) FROM auth_rate_limits").scalar() == 0
    finally:
        limiter_engine.dispose()

    # Startup verification accepts the migrated database and does not mutate it.
    engine = _engine(db_path)
    try:
        migrated_hash = _sha256(db_path)
        db_migrate.verify_current_schema(engine)
        db_migrate.ensure_schema_for_startup(engine)
        assert _sha256(db_path) == migrated_hash
    finally:
        engine.dispose()

    # Idempotent apply/dry-run are no-ops and do not create another snapshot.
    backup_count = len(list(backup_dir.glob("*.bak")))
    again = db_migrate.migrate_database(db_path, apply=True, backup_dir=backup_dir)
    assert again["applied"] is False and again["has_changes"] is False
    assert again["backup"] is None and again["schema_version_before"] == 2
    assert again["preserved_extra_columns"] == ["cutscenes.scheduled_at"]
    dry_again = db_migrate.migrate_database(db_path, apply=False)
    assert dry_again["has_changes"] is False
    assert len(list(backup_dir.glob("*.bak"))) == backup_count


def test_explicit_cli_apply_migrates_legacy_copy_and_reports_backup(tmp_path):
    db_path = tmp_path / "cli-legacy.db"
    _make_realistic_unversioned_legacy(db_path)
    before_rows = _all_rows(db_path)
    backup_dir = tmp_path / "cli-snapshots"
    env = {
        **os.environ,
        "CHATAPP_SECRET": "database-migration-test-secret-never-use-in-production",
        "CHATAPP_DATABASE_URL": "sqlite:///" + db_path.as_posix(),
    }
    applied = subprocess.run(
        [
            sys.executable, "-m", "app.db_migrate", "--db", str(db_path),
            "--apply", "--backup-dir", str(backup_dir),
        ],
        cwd=str(BASE), env=env, capture_output=True, text=True, timeout=120,
    )
    assert applied.returncode == 0, applied.stderr + applied.stdout
    payload = json.loads(applied.stdout)
    assert payload["applied"] is True and payload["schema_version_after"] == 2
    assert Path(payload["backup"]).is_file()
    assert payload["backup_sha256"] == _sha256(Path(payload["backup"]))
    _assert_full_preservation(before_rows, _all_rows(db_path))
    engine = _engine(db_path)
    try:
        db_migrate.verify_current_schema(engine)
    finally:
        engine.dispose()


# ---------------------------------------------------------------------------
# Partial migration and incompatible/unknown schema detection
# ---------------------------------------------------------------------------

def test_partially_migrated_databases_are_detected_and_rejected(tmp_path):
    # Legacy database with an already-created partial v2 limiter table.
    partial_legacy = tmp_path / "partial-legacy.db"
    _make_realistic_unversioned_legacy(partial_legacy)
    conn = sqlite3.connect(str(partial_legacy))
    try:
        conn.execute(
            "CREATE TABLE auth_rate_limits (id VARCHAR(64) PRIMARY KEY)"
        )
        conn.commit()
    finally:
        conn.close()
    _assert_rejected_without_change(
        partial_legacy,
        tmp_path / "backup-partial-legacy",
        "partially migrated database: auth_rate_limits already exists",
        before_snapshot=_all_rows(partial_legacy),
    )

    # A database stamped version 2 but missing auth_rate_limits is partial and
    # must not be silently repaired by dry-run, apply or startup verification.
    missing_v2_table = tmp_path / "v2-missing-table.db"
    _make_current(missing_v2_table)
    conn = sqlite3.connect(str(missing_v2_table))
    try:
        conn.execute("DROP TABLE auth_rate_limits")
        conn.commit()
    finally:
        conn.close()
    _assert_rejected_without_change(
        missing_v2_table,
        tmp_path / "backup-missing-v2",
        "partially migrated or inconsistent schema version 2: missing tables: auth_rate_limits",
        before_snapshot=_all_rows(missing_v2_table),
        check_startup=True,
    )

    # Missing expected limiter index.
    missing_index = tmp_path / "v2-missing-index.db"
    _make_current(missing_index)
    conn = sqlite3.connect(str(missing_index))
    try:
        conn.execute("DROP INDEX ix_auth_rate_limits_expires_at")
        conn.commit()
    finally:
        conn.close()
    _assert_rejected_without_change(
        missing_index,
        tmp_path / "backup-missing-index",
        "missing index auth_rate_limits.ix_auth_rate_limits_expires_at",
        before_snapshot=_all_rows(missing_index),
        check_startup=True,
    )

    # Partially correct limiter table: columns exist but a NOT NULL constraint
    # is wrong, so the table cannot be trusted as schema v2.
    wrong_constraints = tmp_path / "v2-wrong-constraints.db"
    _make_current(wrong_constraints)
    conn = sqlite3.connect(str(wrong_constraints))
    try:
        conn.execute("DROP TABLE auth_rate_limits")
        conn.execute(
            "CREATE TABLE auth_rate_limits ("
            "id VARCHAR(64) NOT NULL PRIMARY KEY, "
            "action VARCHAR(48) NOT NULL, scope VARCHAR(16) NOT NULL, "
            "hits INTEGER DEFAULT 0, "
            "window_started_at FLOAT NOT NULL DEFAULT 0, "
            "blocked_until FLOAT NOT NULL DEFAULT 0, "
            "strike INTEGER NOT NULL DEFAULT 0, "
            "last_attempt_at FLOAT NOT NULL DEFAULT 0, "
            "expires_at FLOAT NOT NULL DEFAULT 0)"
        )
        conn.execute("CREATE INDEX ix_auth_rate_limits_action ON auth_rate_limits (action)")
        conn.execute("CREATE INDEX ix_auth_rate_limits_expires_at ON auth_rate_limits (expires_at)")
        conn.commit()
    finally:
        conn.close()
    _assert_rejected_without_change(
        wrong_constraints,
        tmp_path / "backup-wrong-constraints",
        "incompatible NOT NULL constraint for auth_rate_limits.hits",
        before_snapshot=_all_rows(wrong_constraints),
        check_startup=True,
    )


def test_unknown_incompatible_and_inconsistent_schemas_are_rejected(tmp_path):
    # Random/foreign SQLite database.
    foreign = tmp_path / "foreign.db"
    conn = sqlite3.connect(str(foreign))
    try:
        conn.execute("CREATE TABLE mystery_table (x INTEGER)")
        conn.commit()
    finally:
        conn.close()
    _assert_rejected_without_change(
        foreign,
        tmp_path / "backup-foreign",
        "unexpected tables present: mystery_table",
        before_snapshot=_all_rows(foreign),
        check_startup=True,
    )

    # Unknown extra column on a supported legacy table.
    extra_column = tmp_path / "legacy-extra-column.db"
    _make_realistic_unversioned_legacy(extra_column)
    conn = sqlite3.connect(str(extra_column))
    try:
        conn.execute("ALTER TABLE users ADD COLUMN unexpected_drift TEXT")
        conn.commit()
    finally:
        conn.close()
    _assert_rejected_without_change(
        extra_column,
        tmp_path / "backup-extra-column",
        "unexpected columns present in users: unexpected_drift",
        before_snapshot=_all_rows(extra_column),
    )

    # Unknown missing core column not present in the additive migration map.
    missing_core_column = tmp_path / "legacy-missing-core-column.db"
    _make_realistic_unversioned_legacy(missing_core_column)
    conn = sqlite3.connect(str(missing_core_column))
    try:
        conn.execute("ALTER TABLE users DROP COLUMN password_hash")
        conn.commit()
    finally:
        conn.close()
    _assert_rejected_without_change(
        missing_core_column,
        tmp_path / "backup-missing-core-column",
        "unsupported schema drift: missing column users.password_hash",
        before_snapshot=_all_rows(missing_core_column),
    )

    # Missing required core table (not in the legacy empty-table allowlist).
    missing_core_table = tmp_path / "legacy-missing-core-table.db"
    _make_realistic_unversioned_legacy(missing_core_table)
    conn = sqlite3.connect(str(missing_core_table))
    try:
        conn.execute("PRAGMA foreign_keys=OFF")
        conn.execute("DROP TABLE messages")
        conn.commit()
    finally:
        conn.close()
    _assert_rejected_without_change(
        missing_core_table,
        tmp_path / "backup-missing-core-table",
        "unsupported legacy schema: missing required tables: messages",
        before_snapshot=_all_rows(missing_core_table),
    )

    # Newer-than-supported migration version.
    newer = tmp_path / "newer.db"
    _make_current(newer)
    conn = sqlite3.connect(str(newer))
    try:
        conn.execute(
            "UPDATE schema_migrations SET version = 3, name = 'future_schema' WHERE version = 2"
        )
        conn.execute("PRAGMA user_version = 3")
        conn.commit()
    finally:
        conn.close()
    _assert_rejected_without_change(
        newer,
        tmp_path / "backup-newer",
        "newer than supported version 2",
        before_snapshot=_all_rows(newer),
        check_startup=True,
    )

    # Metadata/PRAGMA user_version mismatch is inconsistent/partial.
    inconsistent = tmp_path / "inconsistent-version.db"
    _make_current(inconsistent)
    conn = sqlite3.connect(str(inconsistent))
    try:
        conn.execute("PRAGMA user_version = 1")
        conn.commit()
    finally:
        conn.close()
    _assert_rejected_without_change(
        inconsistent,
        tmp_path / "backup-inconsistent",
        "inconsistent/partially migrated schema metadata",
        before_snapshot=_all_rows(inconsistent),
        check_startup=True,
    )

    # schema_migrations table exists but is empty (partially initialized).
    empty_history = tmp_path / "empty-history.db"
    _make_current(empty_history)
    conn = sqlite3.connect(str(empty_history))
    try:
        conn.execute("DELETE FROM schema_migrations")
        conn.commit()
    finally:
        conn.close()
    _assert_rejected_without_change(
        empty_history,
        tmp_path / "backup-empty-history",
        "partially initialized schema_migrations table",
        before_snapshot=_all_rows(empty_history),
        check_startup=True,
    )

    # PRAGMA user_version without migration metadata is unknown/incompatible.
    missing_history = tmp_path / "missing-history.db"
    _make_current(missing_history)
    conn = sqlite3.connect(str(missing_history))
    try:
        conn.execute("DROP TABLE schema_migrations")
        conn.execute("PRAGMA user_version = 1")
        conn.commit()
    finally:
        conn.close()
    _assert_rejected_without_change(
        missing_history,
        tmp_path / "backup-missing-history",
        "PRAGMA user_version is 1 but schema_migrations is missing",
        before_snapshot=_all_rows(missing_history),
        check_startup=True,
    )

    # Index with the expected name but wrong columns is incompatible drift.
    wrong_index = tmp_path / "wrong-index.db"
    _make_current(wrong_index)
    conn = sqlite3.connect(str(wrong_index))
    try:
        conn.execute("DROP INDEX ix_users_email")
        conn.execute("CREATE INDEX ix_users_email ON users (username)")
        conn.commit()
    finally:
        conn.close()
    _assert_rejected_without_change(
        wrong_index,
        tmp_path / "backup-wrong-index",
        "incompatible index definition for users.ix_users_email",
        before_snapshot=_all_rows(wrong_index),
        check_startup=True,
    )


def test_backup_failure_stale_lock_and_fault_rollback_leave_database_unchanged(tmp_path):
    db_path = tmp_path / "legacy-rollback.db"
    _make_realistic_unversioned_legacy(db_path)
    before_rows = _all_rows(db_path)
    before_hash = _sha256(db_path)

    # Backup directory path is a regular file: fail before any DDL.
    blocked_backup = tmp_path / "not-a-directory"
    blocked_backup.write_text("blocker", encoding="utf-8")
    with pytest.raises(db_migrate.MigrationError, match="not a directory"):
        db_migrate.migrate_database(db_path, apply=True, backup_dir=blocked_backup)
    assert _all_rows(db_path) == before_rows
    assert _sha256(db_path) == before_hash
    assert not Path(str(db_path) + ".migrate.lock").exists()
    assert "schema_migrations" not in _table_names(db_path)

    # Stale migration lock refuses to start and leaves the existing lock untouched.
    lock_path = Path(str(db_path) + ".migrate.lock")
    lock_path.write_text("stale-lock", encoding="utf-8")
    try:
        with pytest.raises(db_migrate.MigrationError, match="another migration"):
            db_migrate.migrate_database(
                db_path, apply=True, backup_dir=tmp_path / "snapshot-lock",
            )
        assert _all_rows(db_path) == before_rows
        assert lock_path.exists()
    finally:
        lock_path.unlink()

    # Injected fault after the first DDL operation rolls back every change,
    # including schema_migrations creation and the new limiter table/indexes.
    backup_dir = tmp_path / "snapshot-fault"
    with pytest.raises(db_migrate.MigrationError) as excinfo:
        db_migrate.migrate_database(
            db_path, apply=True, backup_dir=backup_dir, fault_after=1,
        )
    message = str(excinfo.value)
    assert "rolled back" in message and "pre-migration snapshot" in message
    assert _all_rows(db_path) == before_rows
    assert "auth_rate_limits" not in _table_names(db_path)
    assert "schema_migrations" not in _table_names(db_path)
    assert not Path(str(db_path) + ".migrate.lock").exists()
    snapshots = list(backup_dir.glob("*.bak"))
    assert len(snapshots) == 1
    assert _all_rows(snapshots[0]) == before_rows

    # Restore rehearsal to a fresh path still works on the pre-migration snapshot.
    restored = tmp_path / "restored-copy.db"
    assert db_migrate.restore_backup(snapshots[0], restored) == restored.resolve()
    assert _all_rows(restored) == before_rows
    original_bytes = restored.read_bytes()
    with pytest.raises(db_migrate.MigrationError, match="refusing to overwrite"):
        db_migrate.restore_backup(snapshots[0], restored)
    assert restored.read_bytes() == original_bytes
