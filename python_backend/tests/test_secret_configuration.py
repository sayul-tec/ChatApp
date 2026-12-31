"""Regression tests for secure runtime configuration and SMTP credential handling.

SAFETY: every subprocess test uses temporary env files and temporary SQLite
databases; the live chat.db, uploads, backups and production secrets are never
opened or modified.  All credentials used here are synthetic test values.
"""
from __future__ import annotations

import json
import logging
import os
import re
import ssl
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path

import pytest

BASE = Path(__file__).resolve().parent.parent
ROOT = BASE.parent
sys.path.insert(0, str(BASE))

TEST_DIR = Path(tempfile.mkdtemp(prefix="chatapp-secret-config-"))
os.environ.setdefault("CHATAPP_DATABASE_URL", f"sqlite:///{(TEST_DIR / 'secret-config.db').as_posix()}")
os.environ.setdefault("CHATAPP_SHOW_2FA_CODES", "1")
os.environ.setdefault("CHATAPP_SECRET", "secret-config-test-secret-never-use-in-production")
os.environ.setdefault("CHATAPP_E2EE_MAX_DEVICES", "10")

from app import config, emailer, env_loader  # noqa: E402
from app.log_redaction import (  # noqa: E402
    REDACTED,
    SensitiveLogFilter,
    redact_log_text,
    redact_sensitive_text,
    register_redaction_secrets,
)

API = "/api/v1"
SMTP_ENV_KEYS = (
    "CHATAPP_SMTP_HOST",
    "CHATAPP_SMTP_PORT",
    "CHATAPP_SMTP_USER",
    "CHATAPP_SMTP_PASSWORD",
    "CHATAPP_SMTP_FROM",
    "CHATAPP_SMTP_SECURITY",
)


def _clean_env(tmp_path: Path, env_text: str | None = None) -> tuple[dict[str, str], Path]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("CHATAPP_")}
    env["CHATAPP_DATABASE_URL"] = "sqlite:///" + (tmp_path / "config-only.db").as_posix()
    env_path = tmp_path / "test.env"
    env_path.write_text(env_text or "", encoding="utf-8")
    env["CHATAPP_ENV_FILE"] = str(env_path)
    return env, env_path


def _run_python(code: str, env: dict[str, str], *, timeout: int = 90) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-c", code],
        cwd=str(BASE),
        env=env,
        capture_output=True,
        text=True,
        timeout=timeout,
    )


def _env_text(values: dict[str, str]) -> str:
    lines = []
    for key, value in values.items():
        escaped = value.replace("\\", "\\\\").replace('"', '\\"')
        lines.append(f'{key}="{escaped}"')
    return "\n".join(lines) + "\n"


def _clear_smtp_env(monkeypatch) -> None:
    for name in SMTP_ENV_KEYS:
        monkeypatch.delenv(name, raising=False)


# ---------------------------------------------------------------------------
# Missing/invalid required configuration and .env parsing
# ---------------------------------------------------------------------------

def test_missing_weak_and_placeholder_secrets_fail_closed(tmp_path):
    env, _ = _clean_env(tmp_path)
    missing = _run_python("import app.config", env)
    assert missing.returncode != 0
    assert "CHATAPP_SECRET" in (missing.stderr + missing.stdout)
    assert "Traceback" in missing.stderr or "ConfigError" in missing.stderr

    for bad_secret in (
        "short-secret",
        "CHANGE_ME_generate_at_least_32_random_characters",
        "net_fix_chat_secret_change_me_2026",
        "<generate-a-secret>",
    ):
        bad_env, _ = _clean_env(tmp_path, _env_text({"CHATAPP_SECRET": bad_secret}))
        result = _run_python("import app.config", bad_env)
        assert result.returncode != 0, "insecure CHATAPP_SECRET was accepted"
        assert "CHATAPP_SECRET" in (result.stderr + result.stdout)
        assert bad_secret not in (result.stderr + result.stdout)


def test_partial_or_invalid_smtp_configuration_fails_closed_without_leaking_values(tmp_path):
    strong_secret = "synthetic-startup-secret-" + uuid.uuid4().hex
    partial_env, _ = _clean_env(tmp_path, _env_text({
        "CHATAPP_SECRET": strong_secret,
        "CHATAPP_SMTP_HOST": "smtp.partial.invalid",
    }))
    partial = _run_python("import app.config", partial_env)
    assert partial.returncode != 0
    assert "SMTP configuration is partial" in partial.stderr
    assert "smtp.partial.invalid" not in (partial.stderr + partial.stdout)
    assert strong_secret not in (partial.stderr + partial.stdout)

    password = "synthetic-smtp-password-value-12345"
    invalid_port_env, _ = _clean_env(tmp_path, _env_text({
        "CHATAPP_SECRET": strong_secret,
        "CHATAPP_SMTP_HOST": "smtp.invalid.test",
        "CHATAPP_SMTP_PORT": "not-a-port",
        "CHATAPP_SMTP_USER": "mailer@invalid.test",
        "CHATAPP_SMTP_PASSWORD": password,
    }))
    bad_port = _run_python("import app.config", invalid_port_env)
    assert bad_port.returncode != 0
    assert "CHATAPP_SMTP_PORT" in bad_port.stderr
    assert password not in (bad_port.stderr + bad_port.stdout)

    example_env, _ = _clean_env(tmp_path, _env_text({
        "CHATAPP_SECRET": strong_secret,
        "CHATAPP_SMTP_HOST": "smtp.invalid.test",
        "CHATAPP_SMTP_PORT": "587",
        "CHATAPP_SMTP_USER": "CHANGE_ME_smtp_username",
        "CHATAPP_SMTP_PASSWORD": password,
    }))
    placeholder = _run_python("import app.config", example_env)
    assert placeholder.returncode != 0
    assert "placeholder" in placeholder.stderr.lower()
    assert password not in (placeholder.stderr + placeholder.stdout)


def test_env_loader_parses_safely_and_does_not_leak_bad_lines(tmp_path, monkeypatch):
    values = {
        "TEST_PLAIN": "plain-value",
        "TEST_QUOTED": "value with spaces and # literal",
        "TEST_ESCAPED": 'line"quote\\slash',
        "TEST_SINGLE": "single # literal",
    }
    env_file = tmp_path / "parse.env"
    env_file.write_text(
        "# comment\n"
        "export TEST_PLAIN=plain-value # trailing comment\n"
        "TEST_QUOTED=\"value with spaces and # literal\" # comment\n"
        "TEST_ESCAPED=\"line\\\"quote\\\\slash\"\n"
        "TEST_SINGLE='single # literal'\n",
        encoding="utf-8",
    )
    for key in values:
        monkeypatch.delenv(key, raising=False)
    assert env_loader.load_env_file(env_file) is True
    assert os.environ["TEST_PLAIN"] == "plain-value"
    assert os.environ["TEST_QUOTED"] == "value with spaces and # literal"
    assert os.environ["TEST_ESCAPED"] == 'line"quote\\slash'
    assert os.environ["TEST_SINGLE"] == "single # literal"
    # Existing process environment wins unless override=True is requested.
    monkeypatch.setenv("TEST_PLAIN", "from-os")
    assert env_loader.load_env_file(env_file) is True
    assert os.environ["TEST_PLAIN"] == "from-os"
    env_loader.load_env_file(env_file, override=True)
    assert os.environ["TEST_PLAIN"] == "plain-value"
    for key in values:
        monkeypatch.delenv(key, raising=False)

    bad_file = tmp_path / "bad.env"
    sentinel = "should-not-appear-in-error-" + uuid.uuid4().hex
    bad_file.write_text(f"INVALID LINE {sentinel}\n", encoding="utf-8")
    with pytest.raises(env_loader.EnvConfigError) as excinfo:
        env_loader.load_env_file(bad_file)
    assert "bad.env:1" in str(excinfo.value)
    assert sentinel not in str(excinfo.value)
    assert sentinel not in repr(excinfo.value)


# ---------------------------------------------------------------------------
# Valid configuration / SMTP settings
# ---------------------------------------------------------------------------

def test_valid_env_file_loads_configuration_and_os_env_overrides(tmp_path):
    strong_secret = "synthetic-env-secret-" + uuid.uuid4().hex
    smtp_password = "synthetic-smtp-password-12345"
    docs_password = "synthetic-docs-password-12345"
    env_text = _env_text({
        "CHATAPP_SECRET": strong_secret,
        "CHATAPP_SMTP_HOST": "smtp.env.invalid",
        "CHATAPP_SMTP_PORT": "465",
        "CHATAPP_SMTP_USER": "mailer@env.invalid",
        "CHATAPP_SMTP_PASSWORD": smtp_password,
        "CHATAPP_DOCS_USER": "docs-test",
        "CHATAPP_DOCS_PASSWORD": docs_password,
    })
    env, _ = _clean_env(tmp_path, env_text)
    code = (
        "import json\n"
        "from app import config\n"
        "config.validate_runtime_config()\n"
        "print(json.dumps({\n"
        "  'email': config.EMAIL_ENABLED,\n"
        "  'host': config.SMTP_HOST,\n"
        "  'port': config.SMTP_PORT,\n"
        "  'security': config.SMTP_SECURITY,\n"
        "  'from_addr': config.SMTP_FROM,\n"
        "  'secret_len': len(config.SECRET_KEY),\n"
        "  'password_len': len(config.SMTP_PASSWORD),\n"
        "  'docs_enabled': bool(config.DOCS_PASSWORD),\n"
        "}))\n"
    )
    result = _run_python(code, env)
    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout)
    assert payload == {
        "email": True,
        "host": "smtp.env.invalid",
        "port": 465,
        "security": "ssl",
        "from_addr": "mailer@env.invalid",
        "secret_len": len(strong_secret),
        "password_len": len(smtp_password),
        "docs_enabled": True,
    }
    output = result.stdout + result.stderr
    for secret_value in (strong_secret, smtp_password, docs_password):
        assert secret_value not in output

    # OS environment variables must take precedence over values in .env.
    override_secret = "synthetic-os-secret-" + uuid.uuid4().hex
    override_env = dict(env)
    override_env.update({
        "CHATAPP_SECRET": override_secret,
        "CHATAPP_SMTP_HOST": "smtp.override.invalid",
    })
    override_result = _run_python(code, override_env)
    assert override_result.returncode == 0, override_result.stderr
    override_payload = json.loads(override_result.stdout)
    assert override_payload["host"] == "smtp.override.invalid"
    assert override_payload["secret_len"] == len(override_secret)
    assert override_secret not in (override_result.stdout + override_result.stderr)


def test_smtp_configuration_modes_and_validation(monkeypatch):
    _clear_smtp_env(monkeypatch)
    host, port, user, password, sender, security, enabled = config._load_smtp_config()
    assert (host, port, user, password, sender, security, enabled) == (
        "", 587, "", "", "", "starttls", False,
    )

    monkeypatch.setenv("CHATAPP_SMTP_HOST", "smtp.test.invalid")
    monkeypatch.setenv("CHATAPP_SMTP_PORT", "465")
    monkeypatch.setenv("CHATAPP_SMTP_USER", "mailer@test.invalid")
    monkeypatch.setenv("CHATAPP_SMTP_PASSWORD", "synthetic password 12345")
    host, port, user, password, sender, security, enabled = config._load_smtp_config()
    assert host == "smtp.test.invalid"
    assert port == 465 and security == "ssl" and enabled is True
    assert password == "syntheticpassword12345"
    assert sender == "mailer@test.invalid"

    monkeypatch.setenv("CHATAPP_SMTP_PORT", "587")
    monkeypatch.setenv("CHATAPP_SMTP_SECURITY", "ssl")
    monkeypatch.setenv("CHATAPP_SMTP_FROM", "ChatApp <no-reply@test.invalid>")
    assert config._load_smtp_config()[5:7] == ("ssl", True)

    monkeypatch.setenv("CHATAPP_SMTP_SECURITY", "none")
    with pytest.raises(config.ConfigError) as excinfo:
        config._load_smtp_config()
    assert "CHATAPP_SMTP_SECURITY" in str(excinfo.value)
    assert "synthetic" not in str(excinfo.value)

    monkeypatch.setenv("CHATAPP_SMTP_SECURITY", "starttls")
    monkeypatch.setenv("CHATAPP_SMTP_PORT", "70000")
    with pytest.raises(config.ConfigError) as excinfo:
        config._load_smtp_config()
    assert "CHATAPP_SMTP_PORT" in str(excinfo.value)
    assert "synthetic" not in str(excinfo.value)

    monkeypatch.setenv("CHATAPP_SMTP_PORT", "587")
    monkeypatch.setenv("CHATAPP_SMTP_PASSWORD", "CHANGE_ME_smtp_password")
    with pytest.raises(config.ConfigError):
        config._load_smtp_config()
    monkeypatch.delenv("CHATAPP_SMTP_PASSWORD")
    with pytest.raises(config.ConfigError) as excinfo:
        config._load_smtp_config()
    assert "partial" in str(excinfo.value).lower()


# ---------------------------------------------------------------------------
# SMTP transport, TLS verification and log redaction
# ---------------------------------------------------------------------------

class _FakeSMTP:
    def __init__(self, host, port, timeout=None, context=None):
        self.host = host
        self.port = port
        self.timeout = timeout
        self.context = context
        self.starttls_context = None
        self.login_args = None
        self.message = None
        self.__class__.instances.append(self)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def starttls(self, *, context=None):
        self.starttls_context = context

    def login(self, user, password):
        self.login_args = (user, password)

    def send_message(self, message):
        self.message = message


def test_smtp_delivery_uses_verified_tls_and_builds_expected_mail(monkeypatch, caplog, capsys):
    _FakeSMTP.instances = []
    monkeypatch.setattr(emailer, "EMAIL_ENABLED", True)
    monkeypatch.setattr(emailer, "SMTP_HOST", "smtp.test.invalid")
    monkeypatch.setattr(emailer, "SMTP_PORT", 587)
    monkeypatch.setattr(emailer, "SMTP_USER", "mailer@test.invalid")
    monkeypatch.setattr(emailer, "SMTP_PASSWORD", "synthetic-smtp-password-12345")
    monkeypatch.setattr(emailer, "SMTP_FROM", "mailer@test.invalid")
    monkeypatch.setattr(emailer, "SMTP_SECURITY", "starttls")
    monkeypatch.setattr(emailer.smtplib, "SMTP", _FakeSMTP)
    monkeypatch.setattr(emailer.smtplib, "SMTP_SSL", _FakeSMTP)
    caplog.set_level(logging.DEBUG, logger="chatapp.email")

    code = "123456"
    assert emailer.send_login_code("recipient@test.invalid", code) is True
    sent = _FakeSMTP.instances[-1]
    assert (sent.host, sent.port, sent.timeout) == ("smtp.test.invalid", 587, 15)
    assert sent.starttls_context is not None
    assert sent.starttls_context.verify_mode == ssl.CERT_REQUIRED
    assert sent.starttls_context.check_hostname is True
    assert sent.login_args == ("mailer@test.invalid", "synthetic-smtp-password-12345")
    assert sent.message["To"] == "recipient@test.invalid"
    assert code in sent.message.get_content()
    assert capsys.readouterr().out == ""
    assert code not in caplog.text

    assert emailer.send_password_reset_code("recipient@test.invalid", "654321", ttl_minutes=10) is True
    reset_sent = _FakeSMTP.instances[-1]
    assert reset_sent.login_args == sent.login_args
    assert "654321" in reset_sent.message.get_content()
    assert "10 minutes" in reset_sent.message.get_content()
    assert "654321" not in caplog.text

    monkeypatch.setattr(emailer, "SMTP_PORT", 465)
    monkeypatch.setattr(emailer, "SMTP_SECURITY", "ssl")
    assert emailer.send_login_code("recipient@test.invalid", "777777") is True
    ssl_sent = _FakeSMTP.instances[-1]
    assert ssl_sent.starttls_context is None
    assert ssl_sent.context is not None
    assert ssl_sent.context.verify_mode == ssl.CERT_REQUIRED
    assert ssl_sent.context.check_hostname is True
    assert capsys.readouterr().out == ""


def test_smtp_failures_and_unconfigured_mode_never_log_or_print_secrets(
    monkeypatch, caplog, capsys
):
    password = "synthetic-smtp-secret-" + uuid.uuid4().hex
    user = "mailer@test.invalid"
    recipient = "recipient@test.invalid"
    code = "246810"

    class FailingSMTP(_FakeSMTP):
        def starttls(self, *, context=None):
            raise RuntimeError(
                f"auth failed password={password} user={user} to={recipient} code={code}"
            )

    monkeypatch.setattr(emailer, "EMAIL_ENABLED", True)
    monkeypatch.setattr(emailer, "SMTP_HOST", "smtp.test.invalid")
    monkeypatch.setattr(emailer, "SMTP_PORT", 587)
    monkeypatch.setattr(emailer, "SMTP_USER", user)
    monkeypatch.setattr(emailer, "SMTP_PASSWORD", password)
    monkeypatch.setattr(emailer, "SMTP_FROM", user)
    monkeypatch.setattr(emailer, "SMTP_SECURITY", "starttls")
    monkeypatch.setattr(emailer.smtplib, "SMTP", FailingSMTP)
    caplog.set_level(logging.DEBUG, logger="chatapp.email")

    assert emailer.send_login_code(recipient, code) is False
    logged = caplog.text
    for sensitive in (password, user, recipient, code):
        assert sensitive not in logged
    assert REDACTED in logged
    captured = capsys.readouterr()
    assert code not in captured.out + captured.err
    assert password not in captured.out + captured.err

    monkeypatch.setattr(emailer, "EMAIL_ENABLED", False)
    caplog.clear()
    assert emailer.send_login_code(recipient, code) is False
    assert emailer.send_password_reset_code(recipient, "135790") is False
    assert code not in caplog.text
    assert "135790" not in caplog.text
    captured = capsys.readouterr()
    assert captured.out == "" and captured.err == ""


def test_log_redaction_covers_smtp_credentials_exceptions_and_exact_secrets(caplog):
    secret = "synthetic-registered-secret-" + uuid.uuid4().hex
    register_redaction_secrets([secret])
    sample = (
        f"password={secret} CHATAPP_SMTP_PASSWORD=another-secret "
        "smtp://mailer:smtp-pass-123@smtp.test.invalid:587 "
        "smtp_user=mailer@test.invalid "
        '{"password": "json-secret", "smtp_password": "json-smtp-secret", '
        '"current_token": "json-current-token", "trusted_token": "json-trusted-token", '
        '"device_token": "json-device-token", "temp_token": "json-temp-token"} '
        "Authorization: Bearer jwt-secret Basic QmFzaWMtc2VjcmV0 "
        "protocol=chatapp.v1.ws-ticket-secret "
        "GET /api/v1/auth/devices?current_token=query-device-secret&device_token=query-device-secret2 "
        "POST /api/v1/auth/ws-ticket?trusted_token=query-trusted-secret"
    )
    redacted = redact_log_text(sample)
    for leaked in (
        secret,
        "another-secret",
        "mailer@test.invalid",
        "smtp-pass-123",
        "json-secret",
        "json-smtp-secret",
        "json-current-token",
        "json-trusted-token",
        "json-device-token",
        "json-temp-token",
        "jwt-secret",
        "QmFzaWMtc2VjcmV0",
        "ws-ticket-secret",
        "query-device-secret",
        "query-device-secret2",
        "query-trusted-secret",
    ):
        assert leaked not in redacted
    assert REDACTED in redacted

    extra = redact_sensitive_text(
        "contact alice@example.test with token top-secret-value",
        extra_emails=["alice@example.test"],
        extra_secrets=["top-secret-value"],
    )
    assert "alice@example.test" not in extra
    assert "top-secret-value" not in extra

    caplog.set_level(logging.ERROR, logger="redaction-test")
    logger = logging.getLogger("redaction-test")
    logger.addFilter(SensitiveLogFilter())
    try:
        raise RuntimeError(f"password={secret}")
    except RuntimeError:
        logger.exception("request failed for %s", "alice@example.test")
    assert secret not in caplog.text
    assert REDACTED in caplog.text


# ---------------------------------------------------------------------------
# Startup, authentication, email verification/OTP, password recovery
# ---------------------------------------------------------------------------

def test_secure_config_startup_preserves_auth_email_verification_and_recovery(tmp_path):
    strong_secret = "synthetic-flow-secret-" + uuid.uuid4().hex
    env_file = tmp_path / "flow.env"
    env_file.write_text(_env_text({"CHATAPP_SECRET": strong_secret}), encoding="utf-8")
    db_path = tmp_path / "flow.db"
    env = {k: v for k, v in os.environ.items() if not k.startswith("CHATAPP_")}
    env.update({
        "CHATAPP_ENV_FILE": str(env_file),
        "CHATAPP_DATABASE_URL": "sqlite:///" + db_path.as_posix(),
        "CHATAPP_SHOW_2FA_CODES": "1",
        "CHATAPP_E2EE_MAX_DEVICES": "10",
    })
    script = r'''
import uuid
from fastapi.testclient import TestClient
from app.main import app

API = "/api/v1"
name = "sec_" + uuid.uuid4().hex[:10]
email = name + "@example.com"
password = "Secure-Startup-Pass-123!"

with TestClient(app, client=("198.51.100.77", 50000)) as client:
    reg = client.post(f"{API}/auth/register", json={
        "username": name, "email": email, "password": password,
    })
    assert reg.status_code == 200, reg.text
    assert client.post(f"{API}/auth/login", json={
        "username": name, "password": "Wrong-Pass-999!",
    }).status_code == 401
    login = client.post(f"{API}/auth/login", json={
        "username": name, "password": password,
    })
    assert login.status_code == 200, login.text
    headers = {"Authorization": "Bearer " + login.json()["access_token"]}

    start = client.post(f"{API}/users/me/2fa/email/start", headers=headers)
    assert start.status_code == 200, start.text
    code = start.json().get("dev_code")
    assert code and len(code) == 6
    assert client.post(f"{API}/users/me/2fa/email/verify", headers=headers,
                       json={"code": code}).status_code == 200

    challenge = client.post(f"{API}/auth/login", json={
        "username": name, "password": password,
    })
    assert challenge.status_code == 200, challenge.text
    challenge_data = challenge.json()
    assert challenge_data.get("requires_2fa") is True
    assert challenge_data.get("method") == "email"
    login_code = challenge_data.get("dev_code")
    assert login_code and len(login_code) == 6
    verified = client.post(f"{API}/auth/login/email/verify", json={
        "temp_token": challenge_data["temp_token"], "code": login_code,
    })
    assert verified.status_code == 200, verified.text
    assert verified.json().get("access_token")

    name2 = "sec_" + uuid.uuid4().hex[:10]
    email2 = name2 + "@example.com"
    reg2 = client.post(f"{API}/auth/register", json={
        "username": name2, "email": email2, "password": password,
    })
    assert reg2.status_code == 200, reg2.text
    forgot = client.post(f"{API}/auth/password/forgot", json={"email": email2})
    assert forgot.status_code == 200, forgot.text
    reset_code = forgot.json().get("dev_code")
    assert reset_code and len(reset_code) == 6
    new_password = "Recovered-Startup-Pass-456!"
    reset = client.post(f"{API}/auth/password/reset", json={
        "email": email2, "code": reset_code, "new_password": new_password,
    })
    assert reset.status_code == 200, reset.text
    assert client.post(f"{API}/auth/login", json={
        "username": name2, "password": password,
    }).status_code == 401
    assert client.post(f"{API}/auth/login", json={
        "username": name2, "password": new_password,
    }).status_code == 200
print("SECURE_CONFIG_AUTH_FLOW_OK")
'''
    result = _run_python(script, env, timeout=180)
    assert result.returncode == 0, result.stderr + result.stdout
    assert "SECURE_CONFIG_AUTH_FLOW_OK" in result.stdout
    assert strong_secret not in (result.stdout + result.stderr)


# ---------------------------------------------------------------------------
# Old secret artifacts / Windows launcher hygiene
# ---------------------------------------------------------------------------

def test_launcher_examples_and_gitignore_contain_no_plaintext_secrets():
    run_bat = (BASE / "run.bat").read_text(encoding="utf-8")
    assert "CHATAPP_ENV_FILE" not in run_bat  # config loads .env itself
    assert ".env" in run_bat
    assert "protect_secret.ps1" in run_bat
    assert not re.search(
        r"(?im)^\s*set\s+\"?CHATAPP_[A-Z0-9_]*(?:PASSWORD|SECRET|TOKEN|SMTP|DOCS)[A-Z0-9_]*\s*=",
        run_bat,
    )
    assert "--password" not in run_bat.lower()
    assert not re.search(r"(?i)\b[a-z]{4}(?:\s+[a-z]{4}){3}\b", run_bat)

    example = (BASE / ".env.example").read_text(encoding="utf-8")
    assert "CHATAPP_SECRET=CHANGE_ME" in example
    assert "CHATAPP_SMTP_HOST=CHANGE_ME" in example
    assert "CHATAPP_SMTP_USER=CHANGE_ME" in example
    assert "CHATAPP_SMTP_PASSWORD=CHANGE_ME" in example
    assert "CHATAPP_SMTP_PORT=587" in example
    assert "CHATAPP_DOCS_PASSWORD=CHANGE_ME" in example
    parsed_example = env_loader.parse_env_file(BASE / ".env.example")
    for key in ("CHATAPP_SECRET", "CHATAPP_SMTP_HOST", "CHATAPP_SMTP_USER",
                "CHATAPP_SMTP_PASSWORD", "CHATAPP_DOCS_PASSWORD"):
        assert parsed_example[key].startswith("CHANGE_ME")

    gitignore = (ROOT / ".gitignore").read_text(encoding="utf-8")
    ignore_lines = {line.strip() for line in gitignore.splitlines() if line.strip()}
    for required in (".env", "**/.env", "*.pem", "*.key", "!.env.example"):
        assert required in ignore_lines
    assert (ROOT / "scripts" / "protect_secret.ps1").is_file()
