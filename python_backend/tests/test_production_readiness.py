"""Production-readiness regression tests.

SAFETY: every test uses temporary SQLite databases, temporary upload/backup
directories, and throwaway records under pytest's tmp_path or a fresh temp
directory.  The live chat.db, backups, uploads and accounts are never opened or
modified.  No live credentials are read or printed.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import sqlite3
import subprocess
import sys
import tempfile
import uuid
import zipfile
from datetime import timedelta
from pathlib import Path

import pytest
from sqlalchemy import create_engine, inspect
from sqlalchemy.orm import Session

BASE = Path(__file__).resolve().parent.parent
ROOT = BASE.parent
sys.path.insert(0, str(BASE))
sys.path.insert(0, str(ROOT))

TEST_DIR = Path(tempfile.mkdtemp(prefix="chatapp-production-readiness-"))
os.environ.setdefault("CHATAPP_DATABASE_URL", f"sqlite:///{(TEST_DIR / 'readiness.db').as_posix()}")
os.environ.setdefault("CHATAPP_SHOW_2FA_CODES", "1")
os.environ.setdefault("CHATAPP_SECRET", "readiness-test-secret-never-use-in-production")
os.environ.setdefault("CHATAPP_E2EE_MAX_DEVICES", "10")

from fastapi.testclient import TestClient  # noqa: E402

from app import config, db_migrate, ip_utils, models, module_loader  # noqa: E402
from app.database import Base  # noqa: E402
from app.log_redaction import SensitiveLogFilter, install_log_redaction, redact_log_text  # noqa: E402
from app.main import app as fastapi_app  # noqa: E402

import backup_chatapp  # noqa: E402

API = "/api/v1"


def _sqlite_url(path: Path) -> str:
    return "sqlite:///" + path.as_posix()


def _isolated_engine(path: Path):
    return create_engine(_sqlite_url(path), connect_args={"check_same_thread": False})


def _seed_core_data(session: Session) -> dict:
    """Insert representative accounts, permissions, E2EE envelopes and plaintext."""
    tag = uuid.uuid4().hex[:10]
    alice = models.User(
        id=uuid.uuid4().hex, username=f"alice_{tag}", email=f"alice_{tag}@example.com",
        password_hash="HASH-CANARY-" + uuid.uuid4().hex, token_version=4,
    )
    bob = models.User(
        id=uuid.uuid4().hex, username=f"bob_{tag}", email=f"bob_{tag}@example.com",
        password_hash="HASH-CANARY-" + uuid.uuid4().hex, token_version=2,
    )
    server = models.Server(
        id=uuid.uuid4().hex, name="Preserved server", owner_id=alice.id,
        invite_code=uuid.uuid4().hex[:8],
    )
    member = models.ServerMember(
        id=uuid.uuid4().hex, server_id=server.id, user_id=bob.id, role="admin",
    )
    role = models.Role(
        id=uuid.uuid4().hex, name=f"role_{tag}", color="#00e0ff",
        permissions=json.dumps(["view_admin", "manage_users"]), created_by=alice.id,
    )
    user_role = models.UserRole(
        id=uuid.uuid4().hex, user_id=bob.id, role_id=role.id, granted_by=alice.id,
    )
    channel = models.Channel(id=uuid.uuid4().hex, server_id=server.id, name="general")
    dm = models.DM(id=uuid.uuid4().hex)
    p1 = models.DMParticipant(id=uuid.uuid4().hex, dm_id=dm.id, user_id=alice.id)
    p2 = models.DMParticipant(id=uuid.uuid4().hex, dm_id=dm.id, user_id=bob.id)
    legacy_message = models.Message(
        id=uuid.uuid4().hex, dm_id=dm.id, author_id=alice.id,
        content="LEGACY-PLAINTEXT-CANARY-" + tag, protocol_version=0,
    )
    encrypted_message = models.Message(
        id=uuid.uuid4().hex, dm_id=dm.id, author_id=alice.id, content="",
        protocol_version=1, sender_device_id="dev-alice-000001",
        e2ee_sent_at="2026-12-28T00:00:00.000Z",
    )
    device = models.E2EEDevice(
        id=uuid.uuid4().hex, user_id=alice.id, device_id="dev-alice-000001",
        identity_key="IDENTITY-CANARY-" + uuid.uuid4().hex,
        signing_key="SIGNING-CANARY-" + uuid.uuid4().hex,
        device_signature="DEVICE-SIG-CANARY", device_name="Alice device",
    )
    envelope = models.E2EEMessageEnvelope(
        id=uuid.uuid4().hex, message_id=encrypted_message.id,
        recipient_user_id=bob.id, recipient_device_id="dev-bob-000001",
        sender_user_id=alice.id, sender_device_id=device.device_id,
        protocol="olm_v1", envelope_type=0,
        ciphertext="OLM-CIPHERTEXT-CANARY-" + uuid.uuid4().hex,
        signature="ENVELOPE-SIG-CANARY",
    )
    attachment = models.Attachment(
        id=uuid.uuid4().hex, message_id=legacy_message.id,
        filename="secret.bin", url="/uploads/secret.bin",
        size=27, content_type="application/octet-stream",
    )
    cutscene = models.CutsceneTemplate(
        id=uuid.uuid4().hex, name=f"template_{tag}",
        html="<p>Preserved cutscene</p>", css="p{color:red}", builtin=False,
    )
    reset = models.PasswordResetCode(
        id=uuid.uuid4().hex, user_id=bob.id,
        code_hash="RESET-HASH-CANARY-" + uuid.uuid4().hex,
        expires_at=models.utcnow() + timedelta(hours=1),
    )
    session.add_all([
        alice, bob, server, member, role, user_role, channel, dm, p1, p2,
        legacy_message, encrypted_message, device, envelope, attachment,
        cutscene, reset,
    ])
    session.commit()
    return {"alice": alice.id, "bob": bob.id, "message": legacy_message.id,
            "encrypted_message": encrypted_message.id, "envelope": envelope.id}


def _create_current_db(path: Path, *, record_version: bool = True):
    engine = _isolated_engine(path)
    if record_version:
        db_migrate.ensure_schema_for_startup(engine)
    else:
        Base.metadata.create_all(bind=engine)
    return engine


def _downgrade_to_legacy(path: Path) -> None:
    """Make a synthetic pre-hardening schema with rows preserved."""
    con = sqlite3.connect(str(path))
    try:
        con.execute("PRAGMA foreign_keys=OFF")
        for table in ("auth_rate_limits", "ws_tickets", "refresh_tokens",
                      "e2ee_device_sessions", "auth_sessions"):
            con.execute(f'DROP TABLE IF EXISTS "{table}"')
        drops = {
            "users": ["notification_prefs", "ip_source", "e2ee_directory_revision", "sudo_until"],
            "e2ee_devices": ["auth_session_id"],
            "servers": ["automod"],
            "channels": ["thread_archived", "thread_locked", "slowmode_seconds"],
            "notifications": ["data"],
            "server_members": ["muted_until", "mute_reason", "muted_by"],
            "messages": ["forwarded_from", "forwarded_from_id"],
            "trusted_devices": ["name"],
            "attachments": ["duration"],
        }
        for table, cols in drops.items():
            existing = {row[1] for row in con.execute(f'PRAGMA table_info("{table}")')}
            for col in cols:
                if col in existing:
                    con.execute(f'ALTER TABLE "{table}" DROP COLUMN "{col}"')
        con.commit()
    finally:
        con.close()


def _snapshot(path: Path) -> dict[str, list[tuple]]:
    queries = {
        "users": "SELECT id, username, email, password_hash, token_version FROM users ORDER BY id",
        "server_members": "SELECT id, server_id, user_id, role FROM server_members ORDER BY id",
        "roles": "SELECT id, name, permissions FROM roles ORDER BY id",
        "user_roles": "SELECT id, user_id, role_id, granted_by FROM user_roles ORDER BY id",
        "messages": "SELECT id, dm_id, author_id, content, protocol_version, sender_device_id, e2ee_sent_at FROM messages ORDER BY id",
        "e2ee_devices": "SELECT id, user_id, device_id, identity_key, signing_key, device_signature FROM e2ee_devices ORDER BY id",
        "e2ee_envelopes": "SELECT id, message_id, recipient_device_id, ciphertext, signature FROM e2ee_envelopes ORDER BY id",
        "attachments": "SELECT id, message_id, filename, url, size FROM attachments ORDER BY id",
        "cutscene_templates": "SELECT id, name, html FROM cutscene_templates ORDER BY id",
        "password_reset_codes": "SELECT id, user_id, code_hash FROM password_reset_codes ORDER BY id",
    }
    con = sqlite3.connect(str(path))
    try:
        return {name: con.execute(sql).fetchall() for name, sql in queries.items()}
    finally:
        con.close()


def _inspect_tables_columns(path: Path):
    con = sqlite3.connect(str(path))
    try:
        tables = {row[0] for row in con.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
        )}
        columns = {t: {row[1] for row in con.execute(f'PRAGMA table_info("{t}")')} for t in tables}
        return tables, columns
    finally:
        con.close()


def _make_legacy_database(path: Path) -> dict:
    engine = _create_current_db(path, record_version=False)
    with Session(engine) as session:
        _seed_core_data(session)
    engine.dispose()
    _downgrade_to_legacy(path)
    return _snapshot(path)


# ---------------------------------------------------------------------------
# Safe migration strategy + rollback/restore
# ---------------------------------------------------------------------------

def test_migration_dry_run_apply_preserves_accounts_permissions_e2ee_and_legacy_history(tmp_path):
    db_path = tmp_path / "legacy-chat.db"
    before_rows = _make_legacy_database(db_path)
    before_tables, before_cols = _inspect_tables_columns(db_path)
    assert "auth_sessions" not in before_tables
    assert "auth_rate_limits" not in before_tables
    assert "ip_source" not in before_cols["users"]
    assert "protocol_version" in before_cols["messages"]

    # Run the CLI dry-run in an isolated subprocess to verify no defaults/no writes.
    env = dict(os.environ)
    env["CHATAPP_SECRET"] = "migration-test-secret-never-use-in-production"
    env["CHATAPP_DATABASE_URL"] = _sqlite_url(db_path)
    env.pop("CHATAPP_DOCS_PASSWORD", None)
    dry_cli = subprocess.run(
        [sys.executable, "-m", "app.db_migrate", "--db", str(db_path)],
        cwd=str(BASE), env=env, capture_output=True, text=True, timeout=120,
    )
    assert dry_cli.returncode == 0, dry_cli.stderr + dry_cli.stdout
    dry_payload = json.loads(dry_cli.stdout)
    assert dry_payload["applied"] is False and dry_payload["dry_run"] is True
    assert "users.ip_source" in dry_payload["missing_columns"]
    assert "auth_sessions" in dry_payload["missing_tables"]
    assert "auth_rate_limits" in dry_payload["missing_tables"]
    assert not list(tmp_path.glob("migration-backups"))
    after_dry_tables, _ = _inspect_tables_columns(db_path)
    assert after_dry_tables == before_tables

    backup_dir = tmp_path / "migration-snapshots"
    result = db_migrate.migrate_database(db_path, apply=True, backup_dir=backup_dir)
    assert result["applied"] is True
    assert result["operations_applied"] > 0
    snapshot = Path(result["backup"])
    assert snapshot.parent == backup_dir.resolve() and snapshot.is_file()
    assert result["backup_sha256"] == hashlib.sha256(snapshot.read_bytes()).hexdigest()
    with sqlite3.connect(snapshot) as snap:
        assert snap.execute("PRAGMA quick_check").fetchone()[0] == "ok"
        snap_tables = {r[0] for r in snap.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
        )}
        assert "auth_sessions" not in snap_tables  # snapshot is pre-migration

    # All existing data, including E2EE ciphertext and legacy plaintext, is unchanged.
    assert _snapshot(db_path) == before_rows
    after_tables, after_cols = _inspect_tables_columns(db_path)
    assert "auth_sessions" in after_tables and "schema_migrations" in after_tables
    assert "auth_rate_limits" in after_tables
    assert "ip_source" in after_cols["users"] and "automod" in after_cols["servers"]
    with sqlite3.connect(db_path) as con:
        assert con.execute("PRAGMA quick_check").fetchone()[0] == "ok"
        assert con.execute("PRAGMA user_version").fetchone()[0] == db_migrate.SCHEMA_VERSION
        assert con.execute("SELECT version FROM schema_migrations").fetchone()[0] == db_migrate.SCHEMA_VERSION
        assert con.execute("SELECT COUNT(*) FROM schema_migrations").fetchone()[0] == 1
        assert con.execute("SELECT ip_source FROM users LIMIT 1").fetchone()[0] in ("", None)

    # Idempotent second run is a no-op and creates no extra snapshot.
    snapshots_before = list(backup_dir.glob("*.bak"))
    again = db_migrate.migrate_database(db_path, apply=True, backup_dir=backup_dir)
    assert again["applied"] is False and again["backup"] is None
    assert list(backup_dir.glob("*.bak")) == snapshots_before
    assert not Path(str(db_path) + ".migrate.lock").exists()


def test_migration_failure_rolls_back_and_snapshot_restore_refuses_overwrite(tmp_path):
    db_path = tmp_path / "rollback-chat.db"
    before_rows = _make_legacy_database(db_path)
    before_tables, before_cols = _inspect_tables_columns(db_path)
    backup_dir = tmp_path / "snapshots"

    with pytest.raises(db_migrate.MigrationError) as excinfo:
        db_migrate.migrate_database(
            db_path, apply=True, backup_dir=backup_dir, fault_after=1,
        )
    message = str(excinfo.value)
    assert "rolled back" in message and "pre-migration snapshot" in message
    after_fail_tables, after_fail_cols = _inspect_tables_columns(db_path)
    assert after_fail_tables == before_tables
    assert after_fail_cols == before_cols
    assert _snapshot(db_path) == before_rows
    assert not Path(str(db_path) + ".migrate.lock").exists()
    snapshots = list(backup_dir.glob("*.bak"))
    assert len(snapshots) == 1
    snapshot = snapshots[0]

    restored = tmp_path / "restored-copy.db"
    out = db_migrate.restore_backup(snapshot, restored)
    assert out == restored.resolve()
    assert _snapshot(restored) == before_rows
    assert _inspect_tables_columns(restored)[0] == before_tables
    original_bytes = restored.read_bytes()
    with pytest.raises(db_migrate.MigrationError):
        db_migrate.restore_backup(snapshot, restored)
    assert restored.read_bytes() == original_bytes

    # CLI restore also requires a new output path and leaves an existing file alone.
    cli_existing = subprocess.run(
        [sys.executable, "-m", "app.db_migrate", "--restore-backup", str(snapshot),
         "--output", str(restored)],
        cwd=str(BASE), env={**os.environ, "CHATAPP_SECRET": "migration-test-secret-never-use-in-production"},
        capture_output=True, text=True, timeout=120,
    )
    assert cli_existing.returncode == 1 and "refusing to overwrite" in cli_existing.stderr
    assert restored.read_bytes() == original_bytes


def test_startup_fails_closed_on_outdated_schema_without_modifying_it(tmp_path):
    db_path = tmp_path / "outdated.db"
    _make_legacy_database(db_path)
    before_tables, before_cols = _inspect_tables_columns(db_path)
    engine = _isolated_engine(db_path)
    try:
        with pytest.raises(db_migrate.SchemaOutdatedError) as excinfo:
            db_migrate.ensure_schema_for_startup(engine)
        assert "startup aborted without modifying it" in str(excinfo.value)
        assert "python -m app.db_migrate" in str(excinfo.value)
        tables, cols = _inspect_tables_columns(db_path)
        assert tables == before_tables and cols == before_cols
    finally:
        engine.dispose()

    fresh_path = tmp_path / "fresh.db"
    fresh_engine = _isolated_engine(fresh_path)
    try:
        db_migrate.ensure_schema_for_startup(fresh_engine)
        db_migrate.verify_current_schema(fresh_engine)  # second startup is read-only
        with sqlite3.connect(fresh_path) as con:
            assert con.execute("SELECT version FROM schema_migrations").fetchone()[0] == db_migrate.SCHEMA_VERSION
    finally:
        fresh_engine.dispose()


# ---------------------------------------------------------------------------
# Backup restoration rehearsal on disposable copies
# ---------------------------------------------------------------------------

def test_backup_restore_rehearsal_preserves_accounts_permissions_e2ee_and_legacy_history(tmp_path):
    source_dir = tmp_path / "source"
    uploads = source_dir / "uploads"
    uploads.mkdir(parents=True)
    source_db = source_dir / "chat.db"
    engine = _create_current_db(source_db, record_version=True)
    with Session(engine) as session:
        ids = _seed_core_data(session)
        session.add(models.AuthSession(
            id=uuid.uuid4().hex, user_id=ids["alice"], token_version=4,
            expires_at=models.utcnow() + timedelta(days=1),
        ))
        session.commit()
    engine.dispose()
    upload_canary = b"ENCRYPTED-ATTACHMENT-BYTES-" + uuid.uuid4().hex.encode()
    (uploads / "secret.bin").write_bytes(upload_canary)
    before_rows = _snapshot(source_db)
    source_hash = hashlib.sha256(source_db.read_bytes()).hexdigest()
    out_dir = tmp_path / "backups"
    out_dir.mkdir()
    passphrase = "rehearsal-backup-passphrase-" + uuid.uuid4().hex
    env = {k: v for k, v in os.environ.items() if k != "CHATAPP_BACKUP_KEY"}
    env["CHATAPP_BACKUP_KEY"] = passphrase

    created = subprocess.run(
        [sys.executable, str(ROOT / "backup_chatapp.py"),
         "--db", str(source_db), "--uploads", str(uploads),
         "--out", str(out_dir), "--quiet"],
        cwd=str(ROOT), env=env, capture_output=True, text=True, timeout=180,
    )
    assert created.returncode == 0, created.stderr + created.stdout
    archives = list(out_dir.glob("chatapp-backup-*.zip.enc"))
    assert len(archives) == 1
    assert hashlib.sha256(source_db.read_bytes()).hexdigest() == source_hash

    restored_dir = tmp_path / "disposable-restore"
    restored_dir.mkdir()
    restored_zip = restored_dir / "backup.zip"
    decrypted = subprocess.run(
        [sys.executable, str(ROOT / "backup_chatapp.py"),
         "--decrypt", str(archives[0]), "--output", str(restored_zip)],
        cwd=str(ROOT), env=env, capture_output=True, text=True, timeout=180,
    )
    assert decrypted.returncode == 0, decrypted.stderr + decrypted.stdout
    with zipfile.ZipFile(restored_zip) as zf:
        assert zf.testzip() is None
        manifest = json.loads(zf.read("manifest.json"))
        assert manifest["format"] == 2 and manifest["encrypted"] is True
        for name in zf.namelist():
            target = (restored_dir / name).resolve()
            assert restored_dir.resolve() in target.parents or target == restored_dir.resolve()
        zf.extractall(restored_dir / "extracted")

    restored_db = restored_dir / "extracted" / "chat.db"
    restored_upload = restored_dir / "extracted" / "uploads" / "secret.bin"
    assert restored_db.is_file() and restored_upload.read_bytes() == upload_canary
    with sqlite3.connect(restored_db) as con:
        assert con.execute("PRAGMA quick_check").fetchone()[0] == "ok"
        assert con.execute("SELECT COUNT(*) FROM auth_sessions").fetchone()[0] >= 1
    assert _snapshot(restored_db) == before_rows

    # The restored database already matches the current schema: migration dry-run is clean.
    plan = db_migrate.migrate_database(restored_db, apply=False)
    assert plan["has_changes"] is False
    assert plan["unknown_missing_columns"] == []


# ---------------------------------------------------------------------------
# CSP / third-party IP privacy resolution + IP header trust
# ---------------------------------------------------------------------------

def test_csp_resolution_removes_ipify_and_client_supplied_ip_trust(monkeypatch):
    app_js = (BASE / "web" / "app.js").read_text(encoding="utf-8")
    assert "api.ipify.org" not in app_js
    assert "api6.ipify.org" not in app_js
    assert "api64.ipify.org" not in app_js
    assert "reportPublicIp" not in app_js
    assert "/users/me/client-ip" not in app_js

    import app.main as main_mod
    csp = main_mod._WEB_CSP
    assert "connect-src 'self' ws: wss:;" in csp
    assert "ipify" not in csp and "https:" not in csp
    assert "script-src 'self' blob: 'wasm-unsafe-eval'" in csp

    monkeypatch.setenv("CHATAPP_TRUSTED_PROXIES", "")
    # Direct clients cannot spoof forwarding headers.
    assert ip_utils.extract_ips({"x-forwarded-for": "203.0.113.9"}, "198.51.100.7") == ("198.51.100.7", "")
    assert ip_utils.extract_ips({"cf-connecting-ip": "203.0.113.9"}, "not-an-ip") == ("", "")
    # Trusted proxies: XFF is walked right-to-left, skipping trusted hops.
    monkeypatch.setenv("CHATAPP_TRUSTED_PROXIES", "127.0.0.1/32,10.0.0.0/8")
    assert ip_utils.extract_ips(
        {"x-forwarded-for": "1.1.1.1, 203.0.113.9, 10.0.0.5"}, "127.0.0.1"
    ) == ("203.0.113.9", "")
    assert ip_utils.extract_ips({"cf-connecting-ip": "2001:db8::5"}, "127.0.0.1") == ("", "2001:db8::5")

    # The server-join anti-raid throttle uses the same trusted-peer logic and
    # cannot be bypassed with a spoofed X-Forwarded-For header from a direct client.
    from starlette.requests import Request
    from app.routers import servers as servers_mod

    def make_request(headers: dict[str, str], peer: str) -> Request:
        scope = {
            "type": "http", "method": "POST", "path": "/", "root_path": "",
            "scheme": "http", "query_string": b"", "server": ("testserver", 80),
            "client": (peer, 12345),
            "headers": [(k.lower().encode("latin-1"), v.encode("latin-1")) for k, v in headers.items()],
        }
        return Request(scope)

    monkeypatch.setenv("CHATAPP_TRUSTED_PROXIES", "")
    assert servers_mod._client_address(
        make_request({"x-forwarded-for": "203.0.113.9"}, "198.51.100.7")
    ) == "198.51.100.7"
    monkeypatch.setenv("CHATAPP_TRUSTED_PROXIES", "127.0.0.1/32")
    assert servers_mod._client_address(
        make_request({"x-forwarded-for": "1.1.1.1, 203.0.113.9"}, "127.0.0.1")
    ) == "203.0.113.9"

    # The legacy route ignores spoofed request bodies and only stores server-observed IP.
    with TestClient(fastapi_app, client=("198.51.100.5", 12345)) as client:
        name = "ip_" + uuid.uuid4().hex[:10]
        res = client.post(f"{API}/auth/register", json={
            "username": name, "email": name + "@example.com",
            "password": "Readiness-Pass-123!",
        })
        assert res.status_code == 200, res.text
        headers = {"Authorization": "Bearer " + res.json()["access_token"]}
        user_id = res.json()["user"]["id"]
        spoof = client.post(
            f"{API}/users/me/client-ip", headers=headers,
            json={"ipv4": "203.0.113.250", "ipv6": "2001:db8::250"},
        )
        assert spoof.status_code == 200, spoof.text
        payload = spoof.json()
        assert payload["ipv4"] == "198.51.100.5" and payload["ipv6"] == ""
        assert payload["source"] == "server"
        from app.database import SessionLocal
        with SessionLocal() as db:
            row = db.query(models.User).filter(models.User.id == user_id).one()
            assert row.ipv4 == "198.51.100.5" and row.ipv6 == ""
            assert row.ip_source == "server"


# ---------------------------------------------------------------------------
# Secrets/module loading hardening and WebSocket/log hygiene
# ---------------------------------------------------------------------------

def test_docs_password_has_no_weak_default(monkeypatch):
    monkeypatch.delenv("CHATAPP_DOCS_PASSWORD", raising=False)
    assert config._load_docs_password() == ""
    monkeypatch.setenv("CHATAPP_DOCS_PASSWORD", "short")
    assert config._load_docs_password() == ""
    monkeypatch.setenv("CHATAPP_DOCS_PASSWORD", "ChatApp-Docs-2026")
    assert config._load_docs_password() == ""
    strong = "docs-strong-password-" + uuid.uuid4().hex
    monkeypatch.setenv("CHATAPP_DOCS_PASSWORD", strong)
    assert config._load_docs_password() == strong


def test_module_loader_requires_explicit_strong_key(tmp_path, monkeypatch):
    folder = tmp_path / "modules"
    folder.mkdir()
    marker = tmp_path / "executed.txt"
    module_path = folder / "probe.py"
    strong = "module-strong-key-" + uuid.uuid4().hex
    module_path.write_text(
        f'MODULE_KEY = {strong!r}\n'
        f'from pathlib import Path\nPath({str(marker)!r}).write_text("executed", encoding="utf-8")\n',
        encoding="utf-8",
    )
    monkeypatch.delenv("CHATAPP_MODULE_KEY", raising=False)
    assert module_loader.expected_key() == ""
    assert module_loader.load_modules(app=None, folder=folder) == []
    assert not marker.exists()

    monkeypatch.setenv("CHATAPP_MODULE_KEY", "chatapp-module-key")
    assert module_loader.expected_key() == ""
    assert module_loader.load_modules(app=None, folder=folder) == []
    assert not marker.exists()

    monkeypatch.setenv("CHATAPP_MODULE_KEY", strong)
    assert module_loader.expected_key() == strong
    try:
        assert module_loader.load_modules(app=None, folder=folder) == ["probe"]
        assert marker.read_text(encoding="utf-8") == "executed"
    finally:
        module_loader.LOADED_MODULES.pop("probe", None)
        sys.modules.pop("chatapp_module_probe", None)


def test_websocket_ticket_subprotocol_and_log_redaction():
    app_js = (BASE / "web" / "app.js").read_text(encoding="utf-8")
    assert '"/ws?ticket=' not in app_js
    assert 'new WebSocket(`${proto}//${location.host}/ws`, ["chatapp.v1." + ticket])' in app_js

    install_log_redaction()
    assert SensitiveLogFilter in [type(f) for f in logging.getLogger("uvicorn.access").filters]
    sample = (
        'GET /ws?ticket=WS-TICKET-SECRET&refresh_token=R-SECRET HTTP/1.1 '
        'Authorization: Bearer JWT-SECRET Basic QmFzaWMtU0VDUkVU '
        'protocol="chatapp.v1.SUBPROTO-SECRET"'
    )
    redacted = redact_log_text(sample)
    for secret in ("WS-TICKET-SECRET", "R-SECRET", "JWT-SECRET", "QmFzaWMtU0VDUkVU", "SUBPROTO-SECRET"):
        assert secret not in redacted
    assert "/ws?ticket=[REDACTED]" in redacted
    assert "Authorization: Bearer [REDACTED]" in redacted

    record = logging.LogRecord(
        "uvicorn.access", logging.INFO, __file__, 1,
        '%s - "%s %s HTTP/%s" %d',
        (("127.0.0.1", 50000), "GET", "/ws?ticket=RECORD-SECRET", "1.1", 403), None,
    )
    SensitiveLogFilter().filter(record)
    assert "RECORD-SECRET" not in record.getMessage()
    assert "/ws?ticket=[REDACTED]" in record.getMessage()

    with TestClient(fastapi_app) as client:
        name = "ws_" + uuid.uuid4().hex[:10]
        res = client.post(f"{API}/auth/register", json={
            "username": name, "email": name + "@example.com",
            "password": "Readiness-Pass-123!",
        })
        assert res.status_code == 200, res.text
        headers = {"Authorization": "Bearer " + res.json()["access_token"]}
        ticket = client.post(f"{API}/auth/ws-ticket", headers=headers).json()["ticket"]
        from starlette.websockets import WebSocketDisconnect
        with pytest.raises(WebSocketDisconnect) as excinfo:
            with client.websocket_connect("/ws?ticket=" + ticket) as ws:
                ws.receive_json()
        assert excinfo.value.code == 4401
        with client.websocket_connect("/ws", subprotocols=["chatapp.v1." + ticket]) as ws:
            ws.send_text(json.dumps({"type": 103, "request_id": "prod-hb", "payload": {}}))
            assert ws.receive_json() is not None
