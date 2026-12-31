"""Tests for the local console fallback when email 2FA delivery fails.

SAFETY: throwaway temporary database and synthetic accounts only. The fallback
code must appear only on the server console (stderr), never in the HTTP
response unless the explicit test-only CHATAPP_SHOW_2FA_CODES opt-in is on.
"""
from __future__ import annotations

import os
import re
import sys
import tempfile
import uuid
from pathlib import Path

import pytest

BASE = Path(__file__).resolve().parent.parent
ROOT = BASE.parent
sys.path.insert(0, str(BASE))
sys.path.insert(0, str(ROOT))

FALLBACK_TEST_DIR = Path(tempfile.mkdtemp(prefix="chatapp-2fa-fallback-"))
os.environ.setdefault(
    "CHATAPP_DATABASE_URL",
    f"sqlite:///{(FALLBACK_TEST_DIR / 'fallback.db').as_posix()}",
)
os.environ.setdefault("CHATAPP_SECRET", "twofa-fallback-test-secret-never-use-in-production")

from fastapi.testclient import TestClient  # noqa: E402

from app import twofa_email  # noqa: E402
from app.main import app  # noqa: E402

API = "/api/v1"
FALLBACK_RE = re.compile(r"Local console fallback code:\s*(\d{6})")


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


def _register(client: TestClient, prefix: str = "fallback") -> dict:
    name = f"{prefix}_{uuid.uuid4().hex[:10]}"
    password = "Fallback-Test-Pass-123!"
    email = f"{name}@example.com"
    res = client.post(f"{API}/auth/register", json={
        "username": name,
        "email": email,
        "password": password,
    })
    assert res.status_code == 200, res.text
    return {
        "username": name,
        "email": email,
        "password": password,
        "headers": {"Authorization": "Bearer " + res.json()["access_token"]},
    }


def test_failed_email_2fa_prints_code_only_to_server_console(client, monkeypatch, capsys):
    user = _register(client)
    monkeypatch.setattr(twofa_email.config, "SHOW_2FA_CODES", False)
    monkeypatch.setattr(twofa_email, "send_login_code", lambda _email, _code: False)
    capsys.readouterr()

    setup = client.post(f"{API}/users/me/2fa/email/start", headers=user["headers"])
    assert setup.status_code == 200, setup.text
    setup_data = setup.json()
    assert setup_data["delivery_failed"] is True
    assert setup_data["dev_mode"] is False
    assert "dev_code" not in setup_data
    assert "server console" in setup_data["hint"].lower()

    captured = capsys.readouterr()
    match = FALLBACK_RE.search(captured.err)
    assert match, captured.err
    setup_code = match.group(1)
    assert setup_code not in setup.text
    assert "Keep this server console private" in captured.err

    # The console code still completes normal 2FA enrollment.
    verify_setup = client.post(
        f"{API}/users/me/2fa/email/verify",
        headers=user["headers"],
        json={"code": setup_code},
    )
    assert verify_setup.status_code == 200, verify_setup.text

    capsys.readouterr()
    login = client.post(f"{API}/auth/login", json={
        "username": user["username"],
        "password": user["password"],
    })
    assert login.status_code == 200, login.text
    challenge = login.json()
    assert challenge["requires_2fa"] is True
    assert challenge["method"] == "email"
    assert challenge["delivery_failed"] is True
    assert "dev_code" not in challenge
    assert challenge["dev_mode"] is False

    captured = capsys.readouterr()
    match = FALLBACK_RE.search(captured.err)
    assert match, captured.err
    login_code = match.group(1)
    assert login_code not in login.text

    verified = client.post(f"{API}/auth/login/email/verify", json={
        "temp_token": challenge["temp_token"],
        "code": login_code,
    })
    assert verified.status_code == 200, verified.text
    assert verified.json().get("access_token")


def test_successful_email_2fa_delivery_prints_no_fallback_code(client, monkeypatch, capsys):
    user = _register(client, "delivered")
    monkeypatch.setattr(twofa_email.config, "SHOW_2FA_CODES", False)
    monkeypatch.setattr(twofa_email, "send_login_code", lambda _email, _code: True)
    capsys.readouterr()

    setup = client.post(f"{API}/users/me/2fa/email/start", headers=user["headers"])
    assert setup.status_code == 200, setup.text
    data = setup.json()
    assert data["delivered"] is True
    assert data["delivery_failed"] is False
    assert "dev_code" not in data
    captured = capsys.readouterr()
    assert captured.err == ""
    assert captured.out == ""
    assert "dev_code" not in setup.text
