"""Regression tests for shared authentication abuse protection.

SAFETY: all tests use temporary SQLite databases and throwaway accounts.  The
live chat.db, backups, uploads and production secrets are never opened or
modified.  SMTP is not used: tests rely on the explicit test-only
CHATAPP_SHOW_2FA_CODES opt-in for emailed code values.
"""
from __future__ import annotations

import base64
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import sessionmaker

BASE = Path(__file__).resolve().parent.parent
ROOT = BASE.parent
sys.path.insert(0, str(BASE))
sys.path.insert(0, str(ROOT))

ABUSE_TEST_DIR = Path(tempfile.mkdtemp(prefix="chatapp-auth-abuse-"))
os.environ.setdefault("CHATAPP_DATABASE_URL", f"sqlite:///{(ABUSE_TEST_DIR / 'abuse-api.db').as_posix()}")
os.environ.setdefault("CHATAPP_SECRET", "auth-abuse-test-secret-never-use-in-production")
os.environ.setdefault("CHATAPP_SHOW_2FA_CODES", "1")
os.environ.setdefault("CHATAPP_E2EE_MAX_DEVICES", "10")

from fastapi.testclient import TestClient  # noqa: E402
from cryptography.hazmat.primitives import serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey  # noqa: E402
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey  # noqa: E402

API = "/api/v1"
PASSWORD = "Abuse-Test-Pass-123!"
WRONG = "Definitely-Wrong-Pass-999!"
DEFAULT_IP = "198.51.100.10"


def _uid(prefix: str = "u") -> str:
    return f"{prefix}_{uuid.uuid4().hex[:10]}"


def _app_client(ip: str = DEFAULT_IP) -> TestClient:
    from app.main import app
    return TestClient(app, client=(ip, 50000))


@pytest.fixture(scope="module")
def api():
    from app.main import app
    with TestClient(app, client=(DEFAULT_IP, 50000)) as c:
        yield c


def _register(client: TestClient, *, username: str | None = None,
              email: str | None = None, password: str = PASSWORD,
              expected: int = 200) -> dict:
    name = username or _uid("reg")
    mail = email or f"{name}@example.com"
    res = client.post(f"{API}/auth/register", json={
        "username": name, "email": mail, "password": password,
    })
    assert res.status_code == expected, res.text
    if expected != 200:
        return {"response": res}
    data = res.json()
    return {
        "id": data["user"]["id"],
        "username": name,
        "email": data["user"].get("email", mail),
        "password": password,
        "token": data["access_token"],
        "refresh": data["refresh_token"],
        "headers": {"Authorization": "Bearer " + data["access_token"]},
    }


def _session():
    from app.database import SessionLocal
    return SessionLocal()


def _db_user(user_id: str):
    from app import models
    with _session() as db:
        return db.query(models.User).filter(models.User.id == user_id).one()


def _db_scalar(sql: str, params: tuple = ()):
    from app.database import engine
    with engine.connect() as conn:
        return conn.execute(text(sql), dict(zip([f"p{i}" for i in range(len(params))], params))).scalar()


def _clear_limits():
    from app import auth_abuse
    from app.database import engine
    with engine.begin() as conn:
        conn.execute(text(f"DELETE FROM {auth_abuse.TABLE_NAME}"))


def _enable_email_2fa(client: TestClient, user: dict) -> str:
    start = client.post(f"{API}/users/me/2fa/email/start", headers=user["headers"])
    assert start.status_code == 200, start.text
    code = start.json().get("dev_code")
    assert code, start.text
    verify = client.post(f"{API}/users/me/2fa/email/verify",
                         headers=user["headers"], json={"code": code})
    assert verify.status_code == 200, verify.text
    return code


def _enable_totp(client: TestClient, user: dict) -> str:
    import pyotp
    setup = client.post(f"{API}/users/me/2fa/setup", headers=user["headers"])
    assert setup.status_code == 200, setup.text
    secret = setup.json()["secret"]
    code = pyotp.TOTP(secret).now()
    enable = client.post(f"{API}/users/me/2fa/enable", headers=user["headers"],
                         json={"code": code})
    assert enable.status_code == 200, enable.text
    return secret


def _isolated_engine(tmp_path: Path):
    from app import models
    db_path = tmp_path / f"abuse-{uuid.uuid4().hex}.db"
    engine = create_engine(
        f"sqlite:///{db_path.as_posix()}",
        connect_args={"check_same_thread": False},
    )
    models.AuthRateLimit.__table__.create(engine)
    return engine, db_path


def _bucket(action: str, scope: str, subject: str, rule):
    from app import auth_abuse
    return auth_abuse._bucket(action, scope, subject, rule)


# ---------------------------------------------------------------------------
# Progressive cooldowns and shared atomic limiter semantics
# ---------------------------------------------------------------------------

def test_progressive_cooldowns_reset_on_success_and_expire_strikes(tmp_path):
    from app import auth_abuse as abuse

    engine, _path = _isolated_engine(tmp_path)
    try:
        rule = abuse.LimitRule(
            max_attempts=2, window_seconds=60,
            cooldowns=(10, 30, 60), reset_on_success=True,
            strike_reset_seconds=200,
        )
        bucket = _bucket("unit", "account", "victim", rule)
        t0 = 1_000_000.0

        first = abuse.begin_attempt(engine, [bucket], now=t0)
        abuse.begin_attempt(engine, [bucket], now=t0 + 1)
        with pytest.raises(abuse.RateLimitExceeded) as first_block:
            abuse.begin_attempt(engine, [bucket], now=t0 + 2)
        assert first_block.value.retry_after == 10

        # Cooldown expires; next batch gets the second progressive tier.
        abuse.begin_attempt(engine, [bucket], now=t0 + 12)
        abuse.begin_attempt(engine, [bucket], now=t0 + 13)
        with pytest.raises(abuse.RateLimitExceeded) as second_block:
            abuse.begin_attempt(engine, [bucket], now=t0 + 14)
        assert second_block.value.retry_after == 30

        abuse.begin_attempt(engine, [bucket], now=t0 + 44)
        abuse.begin_attempt(engine, [bucket], now=t0 + 45)
        with pytest.raises(abuse.RateLimitExceeded) as third_block:
            abuse.begin_attempt(engine, [bucket], now=t0 + 46)
        assert third_block.value.retry_after == 60

        # After the strike-decay window, progression starts again at tier 0.
        late = t0 + 47 + 201
        abuse.begin_attempt(engine, [bucket], now=late)
        abuse.begin_attempt(engine, [bucket], now=late + 1)
        with pytest.raises(abuse.RateLimitExceeded) as decayed_block:
            abuse.begin_attempt(engine, [bucket], now=late + 2)
        assert decayed_block.value.retry_after == 10

        # A valid proof clears failure counters for reset-on-success buckets.
        fresh = _bucket("unit", "account", "reset-victim", rule)
        success_reserve = abuse.begin_attempt(engine, [fresh], now=t0)
        abuse.begin_attempt(engine, [fresh], now=t0 + 1)
        abuse.success_attempt(engine, success_reserve, now=t0 + 2)
        abuse.begin_attempt(engine, [fresh], now=t0 + 3)
        abuse.begin_attempt(engine, [fresh], now=t0 + 4)
        with pytest.raises(abuse.RateLimitExceeded):
            abuse.begin_attempt(engine, [fresh], now=t0 + 5)
        assert first is not None
    finally:
        engine.dispose()


def test_concurrent_threads_cannot_race_past_shared_threshold(tmp_path):
    from app import auth_abuse as abuse

    engine, _path = _isolated_engine(tmp_path)
    try:
        rule = abuse.LimitRule(5, 900, (30, 120), reset_on_success=False)
        bucket = _bucket("thread", "account", "same", rule)
        fixed_now = time.time()
        barrier = threading.Barrier(14)

        def attempt(_index: int) -> bool:
            barrier.wait(timeout=15)
            try:
                abuse.begin_attempt(engine, [bucket], now=fixed_now)
                return True
            except abuse.RateLimitExceeded:
                return False

        with ThreadPoolExecutor(max_workers=14) as pool:
            results = list(pool.map(attempt, range(14)))

        assert results.count(True) == 5
        assert results.count(False) == 9
        with engine.connect() as conn:
            row = conn.execute(text(
                "SELECT hits, blocked_until, strike FROM auth_rate_limits"
            )).one()
        assert row.hits == 0
        assert abs(row.blocked_until - (fixed_now + 30)) < 0.01
        assert row.strike == 1
    finally:
        engine.dispose()


def test_multiple_worker_processes_share_account_protection_across_ips(tmp_path):
    from app import auth_abuse as abuse

    engine, db_path = _isolated_engine(tmp_path)
    try:
        account = "shared-victim"
        go_file = tmp_path / "go.flag"
        script = r"""
import json, os, sys, time
from sqlalchemy import create_engine
from app import auth_abuse

url, account, ip, go_file = sys.argv[1:5]
engine = create_engine(url, connect_args={"check_same_thread": False})
allowed = 0
denied = 0
deadline = time.time() + 15
while not os.path.exists(go_file):
    if time.time() > deadline:
        raise SystemExit("barrier timeout")
    time.sleep(0.005)
for _ in range(6):
    try:
        auth_abuse.begin_attempt(engine, auth_abuse.login_rules(account, ip))
        allowed += 1
    except auth_abuse.RateLimitExceeded:
        denied += 1
print(json.dumps({"allowed": allowed, "denied": denied}))
"""
        env = dict(os.environ)
        env["CHATAPP_SECRET"] = os.environ["CHATAPP_SECRET"]
        procs = []
        for index in range(4):
            ip = f"203.0.113.{50 + index}"
            procs.append(subprocess.Popen(
                [sys.executable, "-c", script,
                 f"sqlite:///{db_path.as_posix()}", account, ip, str(go_file)],
                cwd=str(BASE), env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                text=True,
            ))
        time.sleep(0.25)
        go_file.write_text("go", encoding="utf-8")
        payloads = []
        for proc in procs:
            out, err = proc.communicate(timeout=60)
            assert proc.returncode == 0, err
            payloads.append(json.loads(out.strip().splitlines()[-1]))
        assert sum(p["allowed"] for p in payloads) == 20
        assert sum(p["denied"] for p in payloads) == 4

        # A fifth IP is rejected by the shared account bucket (20 attempts).
        with pytest.raises(abuse.RateLimitExceeded) as denied:
            abuse.begin_attempt(
                engine, abuse.login_rules(account, "203.0.113.200"),
            )
        assert denied.value.retry_after == 60
        with engine.connect() as conn:
            account_row = conn.execute(text(
                "SELECT hits, strike, blocked_until FROM auth_rate_limits "
                "WHERE action='login' AND scope='account'"
            )).one()
        assert account_row.hits == 0 and account_row.strike == 1
        assert account_row.blocked_until > time.time()
    finally:
        engine.dispose()


# ---------------------------------------------------------------------------
# Login
# ---------------------------------------------------------------------------

def test_login_limits_generic_errors_case_variants_and_cross_ip_account_lock(api, monkeypatch):
    from app import auth_abuse as abuse
    monkeypatch.setattr(abuse, "LOGIN_PAIR", abuse.LimitRule(2, 900, (30, 120)))
    monkeypatch.setattr(abuse, "LOGIN_ACCOUNT", abuse.LimitRule(4, 3600, (60, 300)))
    monkeypatch.setattr(abuse, "LOGIN_IP", abuse.LimitRule(50, 900, (300,)))

    ip_a = "203.0.113.11"
    ip_b = "203.0.113.12"
    ip_c = "203.0.113.13"
    c_a = _app_client(ip_a)
    c_b = _app_client(ip_b)
    c_c = _app_client(ip_c)
    user = _register(c_a, username=_uid("login"))

    # Existing wrong-password and unknown-username responses are identical.
    wrong = c_a.post(f"{API}/auth/login", json={"username": user["username"], "password": WRONG})
    unknown_name = _uid("missing")
    unknown = c_a.post(f"{API}/auth/login", json={"username": unknown_name, "password": WRONG})
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json()["detail"] == unknown.json()["detail"] == abuse.GENERIC_LOGIN_ERROR

    # Second failure reaches the pair threshold; third triggers a 30s cooldown.
    assert c_a.post(f"{API}/auth/login",
                    json={"username": user["username"], "password": WRONG}).status_code == 401
    blocked = c_a.post(f"{API}/auth/login", json={"username": user["username"], "password": WRONG})
    assert blocked.status_code == 429
    assert blocked.json()["detail"] == abuse.GENERIC_RATE_LIMIT
    assert int(blocked.headers["Retry-After"]) == 30

    # Changing case must not create a fresh bucket.
    case_blocked = c_a.post(f"{API}/auth/login", json={"username": user["username"].upper(), "password": WRONG})
    assert case_blocked.status_code == 429

    # A different IP still has its own pair allowance until the account-wide
    # bucket (2 per IP x 2 IPs = 4) trips, even with more IP rotation.
    for _ in range(2):
        res = c_b.post(f"{API}/auth/login", json={"username": user["username"], "password": WRONG})
        assert res.status_code == 401
    account_blocked = c_c.post(f"{API}/auth/login", json={"username": user["username"], "password": WRONG})
    assert account_blocked.status_code == 429
    assert int(account_blocked.headers["Retry-After"]) == 60

    # Direct limit rows never contain raw identifiers or IP addresses.
    with _session() as db:
        from app import models
        rows = db.query(models.AuthRateLimit).all()
        assert rows
        raw = " ".join(row.id + row.action + row.scope for row in rows)
        assert user["username"].lower() not in raw.lower()
        assert ip_a not in raw and ip_b not in raw
    c_a.close(); c_b.close(); c_c.close()


def test_login_success_resets_progressive_failures_but_not_ip_flood(api, monkeypatch):
    from app import auth_abuse as abuse
    monkeypatch.setattr(abuse, "LOGIN_PAIR", abuse.LimitRule(2, 900, (30, 120)))
    monkeypatch.setattr(abuse, "LOGIN_ACCOUNT", abuse.LimitRule(5, 3600, (60,)))
    c = _app_client("203.0.113.14")
    user = _register(c)

    wrong = lambda: c.post(f"{API}/auth/login", json={"username": user["username"], "password": WRONG})
    assert wrong().status_code == 401  # one failure
    ok = c.post(f"{API}/auth/login", json={"username": user["username"], "password": PASSWORD})
    assert ok.status_code == 200, ok.text
    # Pair/account counters were cleared by success: two more failures allowed.
    assert wrong().status_code == 401
    assert wrong().status_code == 401
    assert wrong().status_code == 429
    c.close()


# ---------------------------------------------------------------------------
# Registration normalization and enumeration resistance
# ---------------------------------------------------------------------------

def test_registration_rate_limits_generic_conflicts_and_case_insensitive_email(api, monkeypatch):
    from app import auth_abuse as abuse
    monkeypatch.setattr(abuse, "REGISTER_IP", abuse.LimitRule(3, 600, (60, 300), reset_on_success=False))
    monkeypatch.setattr(abuse, "REGISTER_USERNAME", abuse.LimitRule(8, 1800, (60,)))
    monkeypatch.setattr(abuse, "REGISTER_EMAIL", abuse.LimitRule(8, 1800, (60,)))

    c = _app_client("203.0.113.20")
    local = _uid("Mixed")
    raw_email = f"{local}@Example.COM"
    user = _register(c, username=_uid("mix"), email=raw_email)
    assert user["email"] == user["email"].strip().lower()
    assert _db_user(user["id"]).email == raw_email.lower()

    # Duplicate email in a different case and duplicate username return the
    # same generic conflict detail (no field-specific account oracle).
    other = _app_client("203.0.113.21")
    dup_email = _register(other, username=_uid("dup"), email=raw_email.upper(), expected=409)
    dup_name = _register(other, username=user["username"].upper(), email=f"{_uid('x')}@example.com", expected=409)
    d1 = dup_email["response"].json()["detail"]
    d2 = dup_name["response"].json()["detail"]
    assert d1 == d2 == abuse.GENERIC_REGISTRATION_ERROR
    for word in ("username", "email", "already", "taken", "registered"):
        assert word not in d1.lower()

    # Flooding unique registrations from one IP reaches the shared IP limit.
    flood = _app_client("203.0.113.22")
    for _ in range(3):
        _register(flood, username=_uid("flood"), email=f"{_uid('f')}@example.com")
    over = _register(flood, username=_uid("over"), email=f"{_uid('o')}@example.com", expected=429)
    assert over["response"].json()["detail"] == abuse.GENERIC_RATE_LIMIT
    assert int(over["response"].headers["Retry-After"]) >= 1
    c.close(); other.close(); flood.close()


# ---------------------------------------------------------------------------
# Forgot/reset password
# ---------------------------------------------------------------------------

def test_password_forgot_and_reset_limits_are_shared_and_generic(api, monkeypatch):
    from app import auth_abuse as abuse
    monkeypatch.setattr(abuse, "PASSWORD_FORGOT_PAIR", abuse.LimitRule(2, 900, (60, 300), reset_on_success=False))
    monkeypatch.setattr(abuse, "PASSWORD_FORGOT_ACCOUNT", abuse.LimitRule(5, 3600, (60,)))
    monkeypatch.setattr(abuse, "PASSWORD_RESET_PAIR", abuse.LimitRule(2, 900, (30, 120)))
    monkeypatch.setattr(abuse, "PASSWORD_RESET_ACCOUNT", abuse.LimitRule(10, 3600, (60,)))
    monkeypatch.setattr(abuse, "PASSWORD_RESET_IP", abuse.LimitRule(50, 900, (300,)))

    register_ip = _app_client("203.0.113.30")
    user = _register(register_ip, email=f"{_uid('reset')}@Example.COM")

    # Forgot responses for existing and absent accounts expose the same generic
    # payload fields (test-only dev_code is excluded from the comparison).
    forgot_ip_a = _app_client("203.0.113.31")
    existing = forgot_ip_a.post(f"{API}/auth/password/forgot", json={"email": user["email"]})
    absent_email = f"{_uid('absent')}@example.com"
    absent = forgot_ip_a.post(f"{API}/auth/password/forgot", json={"email": absent_email})
    assert existing.status_code == absent.status_code == 200
    for field in ("success", "sent", "message"):
        assert existing.json()[field] == absent.json()[field]

    # Same normalized email (including case variants) throttles after 2 sends.
    assert forgot_ip_a.post(f"{API}/auth/password/forgot",
                            json={"email": user["email"].upper()}).status_code == 200
    forgot_blocked = forgot_ip_a.post(f"{API}/auth/password/forgot",
                                      json={"email": user["email"]})
    assert forgot_blocked.status_code == 429
    assert forgot_blocked.json()["detail"] == abuse.GENERIC_RATE_LIMIT
    assert int(forgot_blocked.headers["Retry-After"]) == 60

    # Same sequence for a non-existent email returns the same limit response.
    absent_ip = _app_client("203.0.113.32")
    for _ in range(2):
        assert absent_ip.post(f"{API}/auth/password/forgot",
                              json={"email": absent_email}).status_code == 200
    absent_blocked = absent_ip.post(f"{API}/auth/password/forgot",
                                    json={"email": absent_email})
    assert absent_blocked.status_code == 429
    assert absent_blocked.json()["detail"] == abuse.GENERIC_RATE_LIMIT
    assert int(absent_blocked.headers["Retry-After"]) == 60

    # Reset-code guesses share the same cooldown for known/unknown emails and
    # never distinguish "wrong" from "expired/absent".
    reset_ip_a = _app_client("203.0.113.33")
    wrong_known_1 = reset_ip_a.post(f"{API}/auth/password/reset", json={
        "email": user["email"], "code": "111111", "new_password": "New-Pass-123!",
    })
    wrong_known_2 = reset_ip_a.post(f"{API}/auth/password/reset", json={
        "email": user["email"].upper(), "code": "222222", "new_password": "New-Pass-123!",
    })
    wrong_known_3 = reset_ip_a.post(f"{API}/auth/password/reset", json={
        "email": user["email"], "code": "333333", "new_password": "New-Pass-123!",
    })
    assert wrong_known_1.status_code == wrong_known_2.status_code == 401
    assert wrong_known_1.json()["detail"] == wrong_known_2.json()["detail"] == abuse.GENERIC_RESET_ERROR
    assert wrong_known_3.status_code == 429
    assert int(wrong_known_3.headers["Retry-After"]) == 30

    reset_ip_b = _app_client("203.0.113.34")
    absent_reset_1 = reset_ip_b.post(f"{API}/auth/password/reset", json={
        "email": absent_email, "code": "111111", "new_password": "New-Pass-123!",
    })
    absent_reset_2 = reset_ip_b.post(f"{API}/auth/password/reset", json={
        "email": absent_email, "code": "222222", "new_password": "New-Pass-123!",
    })
    absent_reset_3 = reset_ip_b.post(f"{API}/auth/password/reset", json={
        "email": absent_email, "code": "333333", "new_password": "New-Pass-123!",
    })
    assert absent_reset_1.status_code == absent_reset_2.status_code == 401
    assert absent_reset_1.json()["detail"] == absent_reset_2.json()["detail"] == abuse.GENERIC_RESET_ERROR
    assert absent_reset_3.status_code == 429
    assert int(absent_reset_3.headers["Retry-After"]) == 30
    register_ip.close(); forgot_ip_a.close(); absent_ip.close(); reset_ip_a.close(); reset_ip_b.close()


def test_recovery_flow_still_resets_password_revokes_sessions_and_logs_in(api):
    c = _app_client("203.0.113.35")
    user = _register(c)
    # Existing session works before reset.
    assert c.get(f"{API}/users/me", headers=user["headers"]).status_code == 200

    forgot = c.post(f"{API}/auth/password/forgot", json={"email": user["email"]})
    assert forgot.status_code == 200
    code = forgot.json().get("dev_code")
    assert code, forgot.text
    new_password = "Recovered-Pass-456!"
    reset = c.post(f"{API}/auth/password/reset", json={
        "email": user["email"], "code": code, "new_password": new_password,
    })
    assert reset.status_code == 200, reset.text
    assert reset.json()["sessions_revoked"] is True
    assert c.get(f"{API}/users/me", headers=user["headers"]).status_code == 401
    assert c.post(f"{API}/auth/login", json={
        "username": user["username"], "password": user["password"],
    }).status_code == 401
    ok = c.post(f"{API}/auth/login", json={
        "username": user["username"], "password": new_password,
    })
    assert ok.status_code == 200, ok.text
    c.close()


# ---------------------------------------------------------------------------
# Email verification, 2FA, resend
# ---------------------------------------------------------------------------

def test_email_code_setup_login_limits_and_legitimate_flow(api, monkeypatch):
    from app import auth_abuse as abuse
    monkeypatch.setattr(abuse, "EMAIL_VERIFY_PAIR", abuse.LimitRule(2, 900, (30, 120)))
    monkeypatch.setattr(abuse, "EMAIL_VERIFY_ACCOUNT", abuse.LimitRule(10, 3600, (60,)))
    monkeypatch.setattr(abuse, "EMAIL_VERIFY_IP", abuse.LimitRule(50, 900, (300,)))
    monkeypatch.setattr(abuse, "TWO_FACTOR_PAIR", abuse.LimitRule(2, 900, (30, 120)))
    monkeypatch.setattr(abuse, "TWO_FACTOR_ACCOUNT", abuse.LimitRule(10, 3600, (60,)))
    monkeypatch.setattr(abuse, "EMAIL_RESEND_PAIR", abuse.LimitRule(2, 900, (45,), reset_on_success=False))

    ip_setup = "203.0.113.40"
    c_setup = _app_client(ip_setup)
    setup_user = _register(c_setup, username=_uid("emailsetup"))
    start = c_setup.post(f"{API}/users/me/2fa/email/start", headers=setup_user["headers"])
    assert start.status_code == 200, start.text
    for _ in range(2):
        bad = c_setup.post(f"{API}/users/me/2fa/email/verify",
                           headers=setup_user["headers"], json={"code": "000000"})
        assert bad.status_code == 400
        assert bad.json()["detail"] == abuse.GENERIC_VERIFICATION_ERROR
    third = c_setup.post(f"{API}/users/me/2fa/email/verify",
                         headers=setup_user["headers"], json={"code": "000000"})
    assert third.status_code == 429
    assert int(third.headers["Retry-After"]) == 30
    assert third.json()["detail"] == abuse.GENERIC_RATE_LIMIT

    # Legitimate setup and login-email verification still work on a fresh IP.
    ip_login = "203.0.113.41"
    c_login = _app_client(ip_login)
    user = _register(c_login, username=_uid("emailuser"))
    _enable_email_2fa(c_login, user)
    login = c_login.post(f"{API}/auth/login", json={
        "username": user["username"], "password": user["password"],
    })
    assert login.status_code == 200, login.text
    challenge = login.json()
    assert challenge.get("requires_2fa") is True and challenge.get("method") == "email"
    temp_token = challenge["temp_token"]
    code = challenge.get("dev_code")
    assert code

    # Wrong email login codes are generic and throttle across case/token values.
    for _ in range(2):
        bad = c_login.post(f"{API}/auth/login/email/verify", json={
            "temp_token": temp_token, "code": "000000",
        })
        assert bad.status_code == 401
        assert bad.json()["detail"] == abuse.GENERIC_VERIFICATION_ERROR
    bad_token = c_login.post(f"{API}/auth/login/email/verify", json={
        "temp_token": "not-a-valid-temp-token", "code": "000000",
    })
    # Invalid tokens get the same generic failure and are still counted by the
    # IP bucket; they do not reset the valid token's pair/account cooldown.
    assert bad_token.status_code == 401
    assert bad_token.json()["detail"] == abuse.GENERIC_VERIFICATION_ERROR
    blocked = c_login.post(f"{API}/auth/login/email/verify", json={
        "temp_token": temp_token, "code": "000000",
    })
    assert blocked.status_code == 429
    assert int(blocked.headers["Retry-After"]) == 30

    # Separate IP/user completes login and remembers the device.
    ip_ok = "203.0.113.42"
    c_ok = _app_client(ip_ok)
    user_ok = _register(c_ok, username=_uid("emailok"))
    _enable_email_2fa(c_ok, user_ok)
    login_ok = c_ok.post(f"{API}/auth/login", json={
        "username": user_ok["username"], "password": user_ok["password"],
    })
    assert login_ok.status_code == 200
    ok_challenge = login_ok.json()
    ok_code = ok_challenge["dev_code"]
    verified = c_ok.post(f"{API}/auth/login/email/verify", json={
        "temp_token": ok_challenge["temp_token"], "code": ok_code,
        "remember": True, "device_name": "pytest browser",
    })
    assert verified.status_code == 200, verified.text
    trusted = verified.json().get("trusted_token")
    assert trusted
    # Remembered-device login skips 2FA without reusing any code.
    by_device = c_ok.post(f"{API}/auth/login", json={
        "username": user_ok["username"], "password": user_ok["password"],
        "trusted_token": trusted,
    })
    assert by_device.status_code == 200, by_device.text
    assert "access_token" in by_device.json()
    assert not by_device.json().get("requires_2fa")

    # Resend limiter: the setup start used one of the two sends; age the stored
    # sent timestamp so the next resend is allowed, then the following one trips
    # the shared progressive bucket.
    with _session() as db:
        from app import models
        row = db.query(models.User).filter(models.User.id == user_ok["id"]).one()
        row.otp_sent_at = models.utcnow() - timedelta(seconds=60)
        db.commit()
    resend = c_ok.post(f"{API}/auth/login/email/resend", json={"temp_token": ok_challenge["temp_token"]})
    assert resend.status_code == 200, resend.text
    resend2 = c_ok.post(f"{API}/auth/login/email/resend", json={"temp_token": ok_challenge["temp_token"]})
    assert resend2.status_code == 429
    assert resend2.json()["detail"] == abuse.GENERIC_RATE_LIMIT
    c_setup.close(); c_login.close(); c_ok.close()


def test_totp_two_factor_limits_and_success(api, monkeypatch):
    import pyotp
    from app import auth_abuse as abuse
    monkeypatch.setattr(abuse, "TWO_FACTOR_PAIR", abuse.LimitRule(2, 900, (30, 120)))
    monkeypatch.setattr(abuse, "TWO_FACTOR_ACCOUNT", abuse.LimitRule(10, 3600, (60,)))
    monkeypatch.setattr(abuse, "TWO_FACTOR_IP", abuse.LimitRule(50, 900, (300,)))

    ip = "203.0.113.45"
    c = _app_client(ip)
    user = _register(c, username=_uid("totp"))
    secret = _enable_totp(c, user)
    login = c.post(f"{API}/auth/login", json={
        "username": user["username"], "password": user["password"],
    })
    assert login.status_code == 200
    challenge = login.json()
    assert challenge.get("requires_2fa") and challenge.get("method") == "totp"
    token = challenge["temp_token"]

    bad_code = "000000"
    if pyotp.TOTP(secret).now() == bad_code:
        bad_code = "111111"
    for _ in range(2):
        bad = c.post(f"{API}/auth/login/2fa", json={"temp_token": token, "code": bad_code})
        assert bad.status_code == 401
        assert bad.json()["detail"] == abuse.GENERIC_VERIFICATION_ERROR
    blocked = c.post(f"{API}/auth/login/2fa", json={"temp_token": token, "code": bad_code})
    assert blocked.status_code == 429
    assert int(blocked.headers["Retry-After"]) == 30
    assert blocked.json()["detail"] == abuse.GENERIC_RATE_LIMIT

    # Fresh IP completes TOTP verification; backup codes remain usable later.
    c_ok = _app_client("203.0.113.46")
    user_ok = _register(c_ok, username=_uid("totpok"))
    secret_ok = _enable_totp(c_ok, user_ok)
    login_ok = c_ok.post(f"{API}/auth/login", json={
        "username": user_ok["username"], "password": user_ok["password"],
    })
    challenge_ok = login_ok.json()
    valid_code = pyotp.TOTP(secret_ok).now()
    ok = c_ok.post(f"{API}/auth/login/2fa", json={
        "temp_token": challenge_ok["temp_token"], "code": valid_code,
    })
    assert ok.status_code == 200, ok.text
    assert "access_token" in ok.json()
    c.close(); c_ok.close()


def test_login_code_limits_generic_errors_and_valid_code_recovery(api, monkeypatch):
    from app import auth_abuse as abuse, models, security

    monkeypatch.setattr(abuse, "LOGIN_CODE_SECRET", abuse.LimitRule(2, 900, (60, 300)))
    monkeypatch.setattr(abuse, "LOGIN_CODE_IP", abuse.LimitRule(50, 900, (300,), reset_on_success=False))

    c_a = _app_client("203.0.113.43")
    c_b = _app_client("203.0.113.44")
    user = _register(c_a, username=_uid("logincode"))
    bad_code = "AAAA-BBBB-CCCC"
    for _ in range(2):
        bad = c_a.post(f"{API}/auth/login/code", json={"code": bad_code})
        assert bad.status_code == 401
        assert bad.json()["detail"] == "Invalid or expired one-time code"
    # Casing/format changes normalize to the same code bucket; rotating IPs
    # cannot bypass the code-specific cooldown.
    blocked = c_b.post(f"{API}/auth/login/code", json={"code": bad_code.lower()})
    assert blocked.status_code == 429
    assert blocked.json()["detail"] == abuse.GENERIC_RATE_LIMIT
    assert int(blocked.headers["Retry-After"]) == 60

    # A valid unused superadmin code still signs in across a fresh IP.
    raw_code = security.generate_login_code()
    with _session() as db:
        row = models.LoginCode(
            user_id=user["id"],
            code_hash=security.hash_login_code(raw_code),
            token_version=0,
            created_by="admin",
            created_by_username="admin",
            expires_at=models.utcnow() + timedelta(minutes=5),
        )
        db.add(row)
        db.commit()
    formatted = f"{raw_code[:4].lower()}-{raw_code[4:8]}-{raw_code[8:]}"
    ok = c_b.post(f"{API}/auth/login/code", json={"code": formatted})
    assert ok.status_code == 200, ok.text
    assert "access_token" in ok.json()
    c_a.close(); c_b.close()


# ---------------------------------------------------------------------------
# Secret-word / password re-confirmation
# ---------------------------------------------------------------------------

def test_secret_word_password_confirmation_and_sudo_limits(api, monkeypatch):
    from app import auth_abuse as abuse
    monkeypatch.setattr(abuse, "SECRET_WORD_PAIR", abuse.LimitRule(2, 900, (30, 120)))
    monkeypatch.setattr(abuse, "SECRET_WORD_ACCOUNT", abuse.LimitRule(10, 3600, (60,)))
    monkeypatch.setattr(abuse, "SECRET_WORD_IP", abuse.LimitRule(50, 900, (300,)))

    ip = "203.0.113.50"
    c = _app_client(ip)
    user = _register(c, username=_uid("secret"))
    for _ in range(2):
        bad = c.post(f"{API}/users/me/password", headers=user["headers"], json={
            "old_password": WRONG, "new_password": "Another-Pass-789!",
        })
        assert bad.status_code == 400
        assert bad.json()["detail"] == abuse.GENERIC_CURRENT_PASSWORD_ERROR
    blocked = c.post(f"{API}/users/me/password", headers=user["headers"], json={
        "old_password": WRONG, "new_password": "Another-Pass-789!",
    })
    assert blocked.status_code == 429
    assert int(blocked.headers["Retry-After"]) == 30
    assert blocked.json()["detail"] == abuse.GENERIC_RATE_LIMIT

    # Sudo password fallback shares the same policy and generic failures.
    c2 = _app_client("203.0.113.51")
    user2 = _register(c2, username=_uid("sudo"))
    for _ in range(2):
        bad = c2.post(f"{API}/auth/sudo/verify", headers=user2["headers"], json={"code": WRONG})
        assert bad.status_code == 401
        assert bad.json()["detail"] == abuse.GENERIC_VERIFICATION_ERROR
    blocked2 = c2.post(f"{API}/auth/sudo/verify", headers=user2["headers"], json={"code": WRONG})
    assert blocked2.status_code == 429
    assert int(blocked2.headers["Retry-After"]) == 30

    # Legitimate password confirmation works from a fresh IP and revokes sessions.
    c3 = _app_client("203.0.113.52")
    user3 = _register(c3, username=_uid("passok"))
    changed = c3.post(f"{API}/users/me/password", headers=user3["headers"], json={
        "old_password": PASSWORD, "new_password": "Changed-Pass-321!",
    })
    assert changed.status_code == 200, changed.text
    assert c3.get(f"{API}/users/me", headers=user3["headers"]).status_code == 401
    assert c3.post(f"{API}/auth/login", json={
        "username": user3["username"], "password": "Changed-Pass-321!",
    }).status_code == 200

    # Legitimate sudo password confirmation opens the window.
    c4 = _app_client("203.0.113.53")
    user4 = _register(c4, username=_uid("sudook"))
    sudo_ok = c4.post(f"{API}/auth/sudo/verify", headers=user4["headers"], json={"code": PASSWORD})
    assert sudo_ok.status_code == 200, sudo_ok.text
    assert sudo_ok.json()["success"] is True
    c.close(); c2.close(); c3.close(); c4.close()


# ---------------------------------------------------------------------------
# New-device registration (E2EE device verification/registration endpoint)
# ---------------------------------------------------------------------------

def _b64(raw: bytes) -> str:
    return base64.b64encode(raw).decode("ascii")


class _DeviceKeys:
    def __init__(self):
        import uuid as _uuid
        self.device_id = "dev-" + _uuid.uuid4().hex[:16]
        self.signing = Ed25519PrivateKey.generate()
        self.signing_b64 = _b64(self.signing.public_key().public_bytes(
            serialization.Encoding.Raw, serialization.PublicFormat.Raw))
        self.identity_b64 = _b64(X25519PrivateKey.generate().public_key().public_bytes(
            serialization.Encoding.Raw, serialization.PublicFormat.Raw))

    def payload(self, user_id: str) -> dict:
        from app import e2ee
        sig = _b64(self.signing.sign(e2ee.device_signing_payload(
            user_id, self.device_id, self.identity_b64, self.signing_b64,
        ).encode("utf-8")))
        return {
            "device_id": self.device_id,
            "identity_key": self.identity_b64,
            "signing_key": self.signing_b64,
            "device_signature": sig,
            "device_name": "pytest new device",
            "one_time_keys": [],
            "fallback_key": None,
        }


def test_new_device_verification_registration_limits_across_ips(api, monkeypatch):
    from app import auth_abuse as abuse
    monkeypatch.setattr(abuse, "NEW_DEVICE_PAIR", abuse.LimitRule(1, 900, (60,), reset_on_success=False))
    monkeypatch.setattr(abuse, "NEW_DEVICE_ACCOUNT", abuse.LimitRule(2, 900, (90,), reset_on_success=False))
    monkeypatch.setattr(abuse, "NEW_DEVICE_IP", abuse.LimitRule(10, 900, (300,), reset_on_success=False))

    ip_a = "203.0.113.60"
    ip_b = "203.0.113.61"
    ip_c = "203.0.113.62"
    c_a = _app_client(ip_a)
    c_b = _app_client(ip_b)
    c_c = _app_client(ip_c)
    user = _register(c_a, username=_uid("device"))
    first = _DeviceKeys()
    registered = c_a.post(f"{API}/e2ee/devices", headers=user["headers"],
                          json=first.payload(user["id"]))
    assert registered.status_code == 200, registered.text
    assert registered.json()["device"]["device_id"] == first.device_id

    # Same account + same IP is throttled even for a different new device.
    second = _DeviceKeys()
    same_ip = c_a.post(f"{API}/e2ee/devices", headers=user["headers"],
                       json=second.payload(user["id"]))
    assert same_ip.status_code == 429
    assert int(same_ip.headers["Retry-After"]) == 60
    assert same_ip.json()["detail"] == abuse.GENERIC_RATE_LIMIT

    # A second IP is still allowed (pair-bucket denial consumed nothing).
    registered_b = c_b.post(f"{API}/e2ee/devices", headers=user["headers"],
                            json=second.payload(user["id"]))
    assert registered_b.status_code == 200, registered_b.text

    # A third IP is stopped by the shared account-level new-device bucket.
    third = _DeviceKeys()
    other_ip = c_c.post(f"{API}/e2ee/devices", headers=user["headers"],
                        json=third.payload(user["id"]))
    assert other_ip.status_code == 429
    assert int(other_ip.headers["Retry-After"]) == 90

    # Existing signed directory/session remains usable.
    directory = c_b.get(f"{API}/e2ee/devices", headers=user["headers"])
    assert directory.status_code == 200
    ids = [d["device_id"] for d in directory.json()["devices"]]
    assert first.device_id in ids and second.device_id in ids and third.device_id not in ids
    c_a.close(); c_b.close(); c_c.close()


def test_totp_enable_and_disable_verification_are_rate_limited(api, monkeypatch):
    import pyotp
    from app import auth_abuse as abuse
    monkeypatch.setattr(abuse, "TWO_FACTOR_PAIR", abuse.LimitRule(2, 900, (30, 120)))
    monkeypatch.setattr(abuse, "TWO_FACTOR_ACCOUNT", abuse.LimitRule(10, 3600, (60,)))
    monkeypatch.setattr(abuse, "TWO_FACTOR_IP", abuse.LimitRule(50, 900, (300,)))

    c_enable = _app_client("203.0.113.47")
    enable_user = _register(c_enable, username=_uid("totpen"))
    setup = c_enable.post(f"{API}/users/me/2fa/setup", headers=enable_user["headers"])
    assert setup.status_code == 200
    for _ in range(2):
        bad = c_enable.post(f"{API}/users/me/2fa/enable", headers=enable_user["headers"],
                            json={"code": "000000"})
        assert bad.status_code == 400
        assert bad.json()["detail"] == abuse.GENERIC_VERIFICATION_ERROR
    blocked_enable = c_enable.post(f"{API}/users/me/2fa/enable",
                                   headers=enable_user["headers"], json={"code": "000000"})
    assert blocked_enable.status_code == 429
    assert int(blocked_enable.headers["Retry-After"]) == 30
    assert blocked_enable.json()["detail"] == abuse.GENERIC_RATE_LIMIT

    c_disable = _app_client("203.0.113.48")
    disable_user = _register(c_disable, username=_uid("totpdis"))
    secret = _enable_totp(c_disable, disable_user)
    for _ in range(2):
        bad = c_disable.post(f"{API}/users/me/2fa/disable",
                             headers=disable_user["headers"], json={"code": "000000"})
        assert bad.status_code == 400
        assert bad.json()["detail"] == abuse.GENERIC_VERIFICATION_ERROR
    blocked_disable = c_disable.post(f"{API}/users/me/2fa/disable",
                                     headers=disable_user["headers"], json={"code": "000000"})
    assert blocked_disable.status_code == 429
    assert int(blocked_disable.headers["Retry-After"]) == 30

    # A fresh user can still disable with a valid TOTP code.
    c_ok = _app_client("203.0.113.49")
    ok_user = _register(c_ok, username=_uid("totpdisok"))
    ok_secret = _enable_totp(c_ok, ok_user)
    valid = pyotp.TOTP(ok_secret).now()
    ok = c_ok.post(f"{API}/users/me/2fa/disable", headers=ok_user["headers"],
                   json={"code": valid})
    assert ok.status_code == 200, ok.text
    assert _db_user(ok_user["id"]).totp_enabled is False
    assert secret
    c_enable.close(); c_disable.close(); c_ok.close()


def test_deactivated_login_is_generic_and_reactivation_flow_still_works(api):
    from app import auth_abuse as abuse
    from app import models

    c = _app_client("203.0.113.55")
    user = _register(c, username=_uid("reactivate"))
    with _session() as db:
        row = db.query(models.User).filter(models.User.id == user["id"]).one()
        row.deactivated = True
        db.commit()

    # Correct and incorrect password for a deactivated account look identical.
    right_pw = c.post(f"{API}/auth/login", json={
        "username": user["username"], "password": user["password"],
    })
    wrong_pw = c.post(f"{API}/auth/login", json={
        "username": user["username"], "password": WRONG,
    })
    assert right_pw.status_code == wrong_pw.status_code == 401
    assert right_pw.json()["detail"] == wrong_pw.json()["detail"] == abuse.GENERIC_LOGIN_ERROR

    start = c.post(f"{API}/auth/reactivate/start", json={
        "username": user["username"], "password": user["password"],
    })
    assert start.status_code == 200, start.text
    start_data = start.json()
    assert start_data["method"] == "email"
    code = start_data.get("dev_code")
    assert code
    verified = c.post(f"{API}/auth/reactivate/verify", json={
        "username": user["username"], "password": user["password"], "code": code,
    })
    assert verified.status_code == 200, verified.text
    login = c.post(f"{API}/auth/login", json={
        "username": user["username"], "password": user["password"],
    })
    assert login.status_code == 200, login.text
    c.close()


# ---------------------------------------------------------------------------
# Migration v1 -> v2 adds only the shared limiter table
# ---------------------------------------------------------------------------

def test_schema_v1_to_v2_migration_adds_shared_limiter_and_preserves_data(tmp_path):
    from app import db_migrate, models
    db_path = tmp_path / "v1.db"
    engine = create_engine(f"sqlite:///{db_path.as_posix()}", connect_args={"check_same_thread": False})
    try:
        db_migrate.create_fresh_schema(engine)
        with engine.begin() as conn:
            conn.exec_driver_sql("DROP TABLE auth_rate_limits")
            conn.exec_driver_sql("DELETE FROM schema_migrations")
            conn.exec_driver_sql(
                "INSERT INTO schema_migrations(version, name, applied_at, backup_sha256) "
                "VALUES (1, 'security_hardening_baseline', '2026-12-28T00:00:00+00:00', '')"
            )
            conn.exec_driver_sql("PRAGMA user_version = 1")
        Session = sessionmaker(bind=engine)
        with Session() as db:
            db.add(models.User(
                username="migrate_keep",
                email="migrate_keep@example.com",
                password_hash="HASH-CANARY-MIGRATION",
                token_version=7,
            ))
            db.commit()
    finally:
        engine.dispose()

    dry = db_migrate.migrate_database(db_path, apply=False)
    assert dry["dry_run"] is True and dry["applied"] is False
    assert dry["schema_version_before"] == 1
    assert dry["schema_version_target"] == 2
    assert "auth_rate_limits" in dry["missing_tables"]
    assert dry["has_changes"] is True

    backup_dir = tmp_path / "snapshots"
    applied = db_migrate.migrate_database(db_path, apply=True, backup_dir=backup_dir)
    assert applied["applied"] is True
    assert Path(applied["backup"]).is_file()
    assert Path(applied["backup"]).parent == backup_dir

    con = sqlite3.connect(db_path)
    try:
        tables = {r[0] for r in con.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        )}
        assert "auth_rate_limits" in tables
        versions = [r[0] for r in con.execute(
            "SELECT version FROM schema_migrations ORDER BY version"
        )]
        assert versions == [1, 2]
        assert con.execute("PRAGMA user_version").fetchone()[0] == 2
        row = con.execute(
            "SELECT username, email, password_hash, token_version FROM users WHERE username='migrate_keep'"
        ).fetchone()
        assert row == ("migrate_keep", "migrate_keep@example.com", "HASH-CANARY-MIGRATION", 7)
    finally:
        con.close()

    again = db_migrate.migrate_database(db_path, apply=True, backup_dir=backup_dir)
    assert again["applied"] is False and again["has_changes"] is False
    assert len(list(backup_dir.glob("*.bak"))) == 1
