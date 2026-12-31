"""Shared authentication abuse protection.

All authentication/verification throttles are stored in the application's
SQLite database so every worker process sees the same counters and cooldowns.
Mutations run in short ``BEGIN IMMEDIATE`` transactions with a busy timeout;
this makes "reserve an attempt" atomic across threads and worker processes.

Design notes
------------
* Bucket identifiers are keyed hashes (HMAC-SHA256) of action/scope/subject.
  Raw usernames, email addresses, codes and IP addresses are never stored in
  the limiter table.
* Every protected action combines an IP bucket with account/pair buckets:
  - pair bucket: one account from one IP, catches ordinary brute force quickly;
  - account bucket: one account across all IPs, catches IP rotation;
  - IP bucket: one address across accounts, catches password spraying.
* Identity keys use Unicode NFKC + case-insensitive normalization so changing
  email capitalization or Unicode lookalikes cannot create a fresh counter.
* Attempts are reserved *before* expensive password/code verification, so a
  concurrent burst cannot race past the threshold.
* Cooldowns are temporary and progressive (with exponential-style tiers) and
  reset on a successful verification. Bucket rows expire automatically after
  their strike window, so there is no permanent attacker-triggered lockout.
* Missing and existing accounts consume the same buckets derived from the
  submitted identifier; results/errors are generic.
"""
from __future__ import annotations

import hashlib
import hmac
import math
import sqlite3
import time
import unicodedata
from dataclasses import dataclass
from typing import Sequence

from fastapi import HTTPException, Request, status

from .config import SECRET_KEY
from .ip_utils import extract_ips

# Generic client-facing messages. They intentionally do not reveal whether an
# account/email/device exists or which bucket was exhausted.
GENERIC_RATE_LIMIT = "Too many attempts. Please wait and try again."
GENERIC_LOGIN_ERROR = "Invalid username or password"
GENERIC_REGISTRATION_ERROR = "Unable to create an account with those details"
GENERIC_ACCOUNT_UPDATE_ERROR = "Unable to update account details"
GENERIC_VERIFICATION_ERROR = "Invalid or expired verification code"
GENERIC_RESET_ERROR = "Invalid or expired reset code"
GENERIC_CURRENT_PASSWORD_ERROR = "Current password is incorrect"

TABLE_NAME = "auth_rate_limits"
MAX_RATE_LIMIT_ROWS = 50_000
SQLITE_BUSY_TIMEOUT_SECONDS = 15.0
STRIKE_RESET_SECONDS = 24 * 60 * 60


def normalize_identifier(value: str) -> str:
    """Normalize an account identifier for rate-limit keys only."""
    text = unicodedata.normalize("NFKC", str(value or "")).strip()
    return text.casefold()


def normalize_email(value: str) -> str:
    """Canonical email form used for lookups and limiter keys."""
    return normalize_identifier(value)


@dataclass(frozen=True)
class LimitRule:
    """One progressive fixed-window failure/attempt bucket policy."""

    max_attempts: int
    window_seconds: int
    cooldowns: tuple[int, ...]
    reset_on_success: bool = True
    strike_reset_seconds: int = STRIKE_RESET_SECONDS

    def __post_init__(self) -> None:
        if self.max_attempts < 1:
            raise ValueError("max_attempts must be >= 1")
        if self.window_seconds < 1:
            raise ValueError("window_seconds must be >= 1")
        if not self.cooldowns or any(int(c) < 1 for c in self.cooldowns):
            raise ValueError("cooldowns must contain positive seconds")


# Central policies. Keep these generous enough for normal use while stopping
# online guessing; per-account limits are deliberately bounded so a
# distributed attacker can only cause temporary delays, never a permanent lock.
LOGIN_PAIR = LimitRule(5, 15 * 60, (30, 120, 600, 1800, 3600))
LOGIN_ACCOUNT = LimitRule(20, 60 * 60, (60, 300, 900))
LOGIN_IP = LimitRule(50, 15 * 60, (300, 900), reset_on_success=False)

REGISTER_IP = LimitRule(10, 10 * 60, (300, 1800, 3600), reset_on_success=False)
REGISTER_USERNAME = LimitRule(8, 30 * 60, (60, 300, 900))
REGISTER_EMAIL = LimitRule(8, 30 * 60, (60, 300, 900))

LOGIN_CODE_IP = LimitRule(10, 15 * 60, (300, 900), reset_on_success=False)
LOGIN_CODE_SECRET = LimitRule(5, 15 * 60, (60, 300, 900))

TWO_FACTOR_PAIR = LimitRule(5, 15 * 60, (30, 120, 600, 1800, 3600))
TWO_FACTOR_ACCOUNT = LimitRule(12, 60 * 60, (60, 300, 900))
TWO_FACTOR_IP = LimitRule(40, 15 * 60, (300, 900), reset_on_success=False)

EMAIL_VERIFY_PAIR = LimitRule(5, 15 * 60, (30, 120, 600, 1800, 3600))
EMAIL_VERIFY_ACCOUNT = LimitRule(12, 60 * 60, (60, 300, 900))
EMAIL_VERIFY_IP = LimitRule(40, 15 * 60, (300, 900), reset_on_success=False)

EMAIL_RESEND_PAIR = LimitRule(3, 15 * 60, (60, 300, 900), reset_on_success=False)
EMAIL_RESEND_ACCOUNT = LimitRule(5, 60 * 60, (300, 900, 1800), reset_on_success=False)
EMAIL_RESEND_IP = LimitRule(10, 15 * 60, (300, 900), reset_on_success=False)

PASSWORD_FORGOT_PAIR = LimitRule(3, 15 * 60, (60, 300, 900), reset_on_success=False)
PASSWORD_FORGOT_ACCOUNT = LimitRule(5, 60 * 60, (300, 900, 1800), reset_on_success=False)
PASSWORD_FORGOT_IP = LimitRule(10, 15 * 60, (300, 900), reset_on_success=False)

PASSWORD_RESET_PAIR = LimitRule(5, 15 * 60, (30, 120, 600, 1800, 3600))
PASSWORD_RESET_ACCOUNT = LimitRule(15, 60 * 60, (60, 300, 900))
PASSWORD_RESET_IP = LimitRule(40, 15 * 60, (300, 900), reset_on_success=False)

# "Secret-word" / password re-confirmation and sudo verification.
SECRET_WORD_PAIR = LimitRule(5, 15 * 60, (30, 120, 600, 1800, 3600))
SECRET_WORD_ACCOUNT = LimitRule(15, 60 * 60, (60, 300, 900))
SECRET_WORD_IP = LimitRule(40, 15 * 60, (300, 900), reset_on_success=False)

REACTIVATE_PAIR = LimitRule(5, 15 * 60, (30, 120, 600, 1800, 3600))
REACTIVATE_ACCOUNT = LimitRule(20, 60 * 60, (60, 300, 900))
REACTIVATE_IP = LimitRule(30, 15 * 60, (300, 900), reset_on_success=False)

# E2EE new-device registration / key-change verification endpoint. Successful
# registrations intentionally count too, so a session cannot spam key changes.
NEW_DEVICE_PAIR = LimitRule(12, 15 * 60, (60, 300, 900), reset_on_success=False)
NEW_DEVICE_ACCOUNT = LimitRule(20, 60 * 60, (300, 900), reset_on_success=False)
NEW_DEVICE_IP = LimitRule(60, 15 * 60, (300, 900), reset_on_success=False)


@dataclass(frozen=True)
class Bucket:
    action: str
    scope: str
    subject: str
    rule: LimitRule


@dataclass(frozen=True)
class AttemptReservation:
    """Buckets reserved by a successful ``begin_attempt`` call."""

    bucket_ids: tuple[str, ...]
    rules: tuple[LimitRule, ...]


class RateLimitExceeded(Exception):
    """Raised when an attempt must be rejected with retry information."""

    def __init__(self, retry_after: int, *, blocked_until: float | None = None):
        self.retry_after = max(1, int(retry_after))
        self.blocked_until = blocked_until
        super().__init__(f"rate limited; retry after {self.retry_after}s")


def _bucket(action: str, scope: str, subject: str, rule: LimitRule) -> Bucket:
    return Bucket(
        action=str(action),
        scope=str(scope),
        subject=str(subject),
        rule=rule,
    )


def _pair_subject(account: str, ip: str) -> str:
    return f"{normalize_identifier(account)}\x1f{ip}"


def login_rules(account: str, ip: str) -> tuple[Bucket, ...]:
    account_key = normalize_identifier(account)
    return (
        _bucket("login", "pair", _pair_subject(account_key, ip), LOGIN_PAIR),
        _bucket("login", "account", account_key, LOGIN_ACCOUNT),
        _bucket("login", "ip", ip, LOGIN_IP),
    )


def register_rules(username: str, email: str, ip: str) -> tuple[Bucket, ...]:
    return (
        _bucket("register", "ip", ip, REGISTER_IP),
        _bucket("register", "username", normalize_identifier(username), REGISTER_USERNAME),
        _bucket("register", "email", normalize_email(email), REGISTER_EMAIL),
    )


def login_code_rules(code: str, ip: str) -> tuple[Bucket, ...]:
    return (
        _bucket("login_code", "ip", ip, LOGIN_CODE_IP),
        _bucket("login_code", "secret", normalize_identifier(code), LOGIN_CODE_SECRET),
    )


def two_factor_rules(account: str, ip: str) -> tuple[Bucket, ...]:
    account_key = normalize_identifier(account)
    return (
        _bucket("two_factor", "pair", _pair_subject(account_key, ip), TWO_FACTOR_PAIR),
        _bucket("two_factor", "account", account_key, TWO_FACTOR_ACCOUNT),
        _bucket("two_factor", "ip", ip, TWO_FACTOR_IP),
    )


def email_verify_rules(account: str, ip: str) -> tuple[Bucket, ...]:
    account_key = normalize_identifier(account)
    return (
        _bucket("email_verify", "pair", _pair_subject(account_key, ip), EMAIL_VERIFY_PAIR),
        _bucket("email_verify", "account", account_key, EMAIL_VERIFY_ACCOUNT),
        _bucket("email_verify", "ip", ip, EMAIL_VERIFY_IP),
    )


def email_resend_rules(account: str, ip: str) -> tuple[Bucket, ...]:
    account_key = normalize_identifier(account)
    return (
        _bucket("email_resend", "pair", _pair_subject(account_key, ip), EMAIL_RESEND_PAIR),
        _bucket("email_resend", "account", account_key, EMAIL_RESEND_ACCOUNT),
        _bucket("email_resend", "ip", ip, EMAIL_RESEND_IP),
    )


def password_forgot_rules(email: str, ip: str) -> tuple[Bucket, ...]:
    email_key = normalize_email(email)
    return (
        _bucket("password_forgot", "pair", _pair_subject(email_key, ip), PASSWORD_FORGOT_PAIR),
        _bucket("password_forgot", "account", email_key, PASSWORD_FORGOT_ACCOUNT),
        _bucket("password_forgot", "ip", ip, PASSWORD_FORGOT_IP),
    )


def password_reset_rules(email: str, ip: str) -> tuple[Bucket, ...]:
    email_key = normalize_email(email)
    return (
        _bucket("password_reset", "pair", _pair_subject(email_key, ip), PASSWORD_RESET_PAIR),
        _bucket("password_reset", "account", email_key, PASSWORD_RESET_ACCOUNT),
        _bucket("password_reset", "ip", ip, PASSWORD_RESET_IP),
    )


def secret_word_rules(account: str, ip: str) -> tuple[Bucket, ...]:
    account_key = normalize_identifier(account)
    return (
        _bucket("secret_word", "pair", _pair_subject(account_key, ip), SECRET_WORD_PAIR),
        _bucket("secret_word", "account", account_key, SECRET_WORD_ACCOUNT),
        _bucket("secret_word", "ip", ip, SECRET_WORD_IP),
    )


def reactivate_rules(account: str, ip: str) -> tuple[Bucket, ...]:
    account_key = normalize_identifier(account)
    return (
        _bucket("reactivate", "pair", _pair_subject(account_key, ip), REACTIVATE_PAIR),
        _bucket("reactivate", "account", account_key, REACTIVATE_ACCOUNT),
        _bucket("reactivate", "ip", ip, REACTIVATE_IP),
    )


def new_device_rules(account: str, ip: str) -> tuple[Bucket, ...]:
    account_key = normalize_identifier(account)
    return (
        _bucket("new_device", "pair", _pair_subject(account_key, ip), NEW_DEVICE_PAIR),
        _bucket("new_device", "account", account_key, NEW_DEVICE_ACCOUNT),
        _bucket("new_device", "ip", ip, NEW_DEVICE_IP),
    )


def bucket_id(bucket: Bucket) -> str:
    """Stable opaque key: no raw identifier/code/IP is persisted."""
    material = (
        f"chatapp-auth-abuse-v1\x1f{bucket.action}\x1f{bucket.scope}\x1f"
        f"{normalize_identifier(bucket.subject)}"
    ).encode("utf-8")
    return hmac.new(SECRET_KEY.encode("utf-8"), material, hashlib.sha256).hexdigest()


def client_ip(request: Request | None) -> str:
    """Return a stable limiter address using trusted-proxy-aware extraction.

    Forwarding headers are considered only from configured trusted proxies.
    The non-IP peer fallback is for in-process ASGI test clients only; real
    uvicorn connections always have an IP address.
    """
    if request is None:
        return "unknown"
    peer = request.client.host if request.client else ""
    ipv4, ipv6 = extract_ips(request.headers, peer)
    if ipv4:
        return ipv4
    if ipv6:
        return ipv6
    fallback = unicodedata.normalize("NFKC", str(peer or "")).strip().casefold()
    if fallback and len(fallback) <= 64:
        return "peer:" + fallback
    return "unknown"


def _sqlite_database_path(engine) -> str:
    """Get the on-disk SQLite database used by this SQLAlchemy engine."""
    url = getattr(engine, "url", None)
    if url is None and hasattr(engine, "get_bind"):
        url = engine.get_bind().url
    if url is None or url.get_backend_name() != "sqlite":
        raise RuntimeError("shared auth abuse limiter requires the SQLite database backend")
    database = url.database
    if not database or database == ":memory:":
        raise RuntimeError("shared auth abuse limiter requires a file-backed SQLite database")
    return str(database)


def _connect(engine) -> sqlite3.Connection:
    conn = sqlite3.connect(
        _sqlite_database_path(engine),
        timeout=SQLITE_BUSY_TIMEOUT_SECONDS,
        isolation_level=None,
    )
    conn.execute(f"PRAGMA busy_timeout = {int(SQLITE_BUSY_TIMEOUT_SECONDS * 1000)}")
    return conn


def _prune(conn: sqlite3.Connection, now: float) -> None:
    conn.execute(f"DELETE FROM {TABLE_NAME} WHERE expires_at <= ?", (now,))
    count = int(conn.execute(f"SELECT COUNT(*) FROM {TABLE_NAME}").fetchone()[0])
    if count > MAX_RATE_LIMIT_ROWS:
        excess = count - MAX_RATE_LIMIT_ROWS
        # Best-effort cap for stale/unblocked rows. Never evict a currently
        # blocked row merely because the table is large: doing so would let a
        # flood of unrelated identifiers erase someone else's cooldown.
        conn.execute(
            f"DELETE FROM {TABLE_NAME} WHERE id IN ("
            f"SELECT id FROM {TABLE_NAME} WHERE blocked_until <= ? "
            f"ORDER BY last_attempt_at ASC, id ASC LIMIT ?)",
            (now, excess),
        )


def _row_expiry(rule: LimitRule, now: float, blocked_until: float = 0.0) -> float:
    longest = max(
        int(rule.window_seconds),
        int(max(rule.cooldowns)),
        int(rule.strike_reset_seconds),
    )
    return max(now + longest, blocked_until + int(rule.strike_reset_seconds))


def _upsert_state(conn: sqlite3.Connection, state: dict, expires_at: float) -> None:
    bucket = state["bucket"]
    row = conn.execute(
        f"SELECT 1 FROM {TABLE_NAME} WHERE id = ?", (state["id"],),
    ).fetchone()
    values = (
        bucket.action,
        bucket.scope,
        state["hits"],
        state["window_started_at"],
        state["blocked_until"],
        state["strike"],
        state["last_attempt_at"],
        expires_at,
        state["id"],
    )
    if row is not None:
        conn.execute(
            f"UPDATE {TABLE_NAME} SET action = ?, scope = ?, hits = ?, "
            f"window_started_at = ?, blocked_until = ?, strike = ?, "
            f"last_attempt_at = ?, expires_at = ? WHERE id = ?",
            values,
        )
    else:
        conn.execute(
            f"INSERT INTO {TABLE_NAME}(action, scope, hits, window_started_at, "
            f"blocked_until, strike, last_attempt_at, expires_at, id) "
            f"VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            values,
        )


def begin_attempt(engine, rules: Sequence[Bucket], *, now: float | None = None) -> AttemptReservation:
    """Atomically reserve one attempt against every supplied bucket.

    Raises :class:`RateLimitExceeded` without consuming an attempt if any
    bucket is currently blocked, or if this attempt would cross a threshold
    (in which case the triggering bucket enters its next progressive cooldown).
    """
    if not rules:
        return AttemptReservation(bucket_ids=(), rules=())
    current = float(time.time() if now is None else now)
    entries = [(bucket, bucket_id(bucket)) for bucket in rules]
    conn = _connect(engine)
    try:
        conn.execute("BEGIN IMMEDIATE")
        try:
            _prune(conn, current)
            states: list[dict] = []
            blocked_retry = 0
            blocked_until_max = 0.0
            for bucket, ident in entries:
                rule = bucket.rule
                row = conn.execute(
                    f"SELECT hits, window_started_at, blocked_until, strike, last_attempt_at "
                    f"FROM {TABLE_NAME} WHERE id = ?",
                    (ident,),
                ).fetchone()
                if row is None:
                    hits, window_started, blocked_until, strike, last_attempt = 0, current, 0.0, 0, 0.0
                else:
                    hits = int(row[0] or 0)
                    window_started = float(row[1] or 0.0)
                    blocked_until = float(row[2] or 0.0)
                    strike = int(row[3] or 0)
                    last_attempt = float(row[4] or 0.0)
                    if blocked_until <= current:
                        blocked_until = 0.0
                    if last_attempt and current - last_attempt > rule.strike_reset_seconds:
                        strike = 0
                    if window_started <= 0 or current - window_started >= rule.window_seconds:
                        if blocked_until <= current:
                            hits = 0
                        window_started = current
                states.append({
                    "bucket": bucket,
                    "id": ident,
                    "hits": hits,
                    "window_started_at": window_started,
                    "blocked_until": blocked_until,
                    "strike": strike,
                    "last_attempt_at": last_attempt,
                    "trigger": False,
                })
                if blocked_until > current:
                    remaining = blocked_until - current
                    blocked_retry = max(blocked_retry, math.ceil(remaining))
                    blocked_until_max = max(blocked_until_max, blocked_until)

            if blocked_retry > 0:
                conn.execute("ROLLBACK")
                raise RateLimitExceeded(blocked_retry, blocked_until=blocked_until_max)

            # Detect every bucket that would cross its limit before mutating
            # any allowed bucket, so a denied request consumes nothing.
            for state in states:
                rule = state["bucket"].rule
                if state["hits"] >= rule.max_attempts:
                    cooldowns = rule.cooldowns
                    index = min(max(state["strike"], 0), len(cooldowns) - 1)
                    cooldown = int(cooldowns[index])
                    state["blocked_until"] = current + cooldown
                    state["strike"] = min(state["strike"] + 1, len(cooldowns))
                    state["hits"] = 0
                    state["window_started_at"] = current
                    state["last_attempt_at"] = current
                    state["trigger"] = True
                    blocked_retry = max(blocked_retry, cooldown)
                    blocked_until_max = max(blocked_until_max, state["blocked_until"])

            if blocked_retry > 0:
                # A threshold was crossed: persist only the triggering
                # cooldown(s); the denied request consumes nothing from the
                # other buckets.
                for state in states:
                    if not state["trigger"]:
                        continue
                    rule = state["bucket"].rule
                    expires_at = _row_expiry(rule, current, state["blocked_until"])
                    _upsert_state(conn, state, expires_at)
                conn.execute("COMMIT")
                # Returned after commit so the cooldown/trigger state persists.
                raise RateLimitExceeded(blocked_retry, blocked_until=blocked_until_max)

            for state in states:
                state["hits"] += 1
                if state["hits"] == 1:
                    state["window_started_at"] = current
                state["last_attempt_at"] = current
                expires_at = _row_expiry(state["bucket"].rule, current, state["blocked_until"])
                _upsert_state(conn, state, expires_at)

            conn.execute("COMMIT")
            return AttemptReservation(
                bucket_ids=tuple(ident for _bucket_item, ident in entries),
                rules=tuple(bucket.rule for bucket, _ident in entries),
            )
        except RateLimitExceeded:
            raise
        except Exception:
            try:
                conn.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            raise
    finally:
        conn.close()


def success_attempt(engine, attempt: AttemptReservation | None, *, now: float | None = None) -> None:
    """Clear progressive counters for rules that reset after a valid proof."""
    if attempt is None:
        return
    ids = [
        ident
        for ident, rule in zip(attempt.bucket_ids, attempt.rules)
        if rule.reset_on_success
    ]
    if not ids:
        return
    conn = _connect(engine)
    try:
        conn.execute("BEGIN IMMEDIATE")
        try:
            placeholders = ",".join("?" for _ in ids)
            conn.execute(f"DELETE FROM {TABLE_NAME} WHERE id IN ({placeholders})", tuple(ids))
            conn.execute("COMMIT")
        except Exception:
            try:
                conn.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            raise
    finally:
        conn.close()


def _resolve_engine(db_or_engine):
    if hasattr(db_or_engine, "get_bind"):
        return db_or_engine.get_bind()
    return db_or_engine


def enforce_begin(db_or_engine, rules: Sequence[Bucket]) -> AttemptReservation:
    """FastAPI-friendly wrapper: translate a limit denial into HTTP 429."""
    try:
        return begin_attempt(_resolve_engine(db_or_engine), rules)
    except RateLimitExceeded as exc:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=GENERIC_RATE_LIMIT,
            headers={"Retry-After": str(exc.retry_after)},
        ) from exc


def enforce_success(db_or_engine, attempt: AttemptReservation | None) -> None:
    success_attempt(_resolve_engine(db_or_engine), attempt)


def clear_all(engine, *, now: float | None = None) -> None:
    """Delete limiter rows (used by tests/administrative maintenance only)."""
    conn = _connect(engine)
    try:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute(f"DELETE FROM {TABLE_NAME}")
        conn.execute("COMMIT")
    finally:
        conn.close()
