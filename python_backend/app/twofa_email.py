"""Email-code two-factor authentication helpers.

The flow mirrors a classic "we emailed you a code" login:

    login  -> issue_email_code()  -> user receives 6-digit code
    user   -> check_email_code()  -> code matches, not expired, not locked out
"""
import sys
from datetime import datetime, timedelta, timezone

from . import config, models
from .emailer import send_login_code
from .security import generate_email_code, hash_password, verify_password

CODE_TTL_SECONDS = 300          # a code is valid for 5 minutes
RESEND_COOLDOWN_SECONDS = 30    # minimum wait between two codes
MAX_ATTEMPTS = 5                # wrong tries before the code is locked out
GENERIC_INVALID = "Invalid or expired verification code"


def is_dev_testing(user: models.User | None) -> bool:
    """Deprecated compatibility shim: fixed developer logins are removed."""
    return False


def is_dev_testing_code(user: models.User | None, code: str) -> bool:
    """Deprecated compatibility shim: fixed developer codes are removed."""
    return False


def _aware(dt: datetime | None) -> datetime | None:
    """SQLite returns naive datetimes; they are stored in UTC."""
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


def seconds_since_sent(user: models.User) -> float:
    """Seconds since the last code was sent (a huge number if never)."""
    sent = _aware(user.otp_sent_at)
    if sent is None:
        return 1e9
    return (datetime.now(timezone.utc) - sent).total_seconds()


def _print_local_fallback_code(code: str) -> None:
    """Print a failed-delivery 2FA code to the local server console only.

    The code is deliberately not added to the HTTP response; the existing
    ``CHATAPP_SHOW_2FA_CODES`` opt-in remains test-only.  Anyone who can read
    this server console/log can read the code, so keep it on the local machine.
    """
    if not code:
        return
    print(
        f"[ChatApp] Email 2FA delivery failed. Local console fallback code: {code} "
        "(valid for 5 minutes). Keep this server console private.",
        file=sys.stderr,
        flush=True,
    )


def issue_email_code(user: models.User, db) -> tuple[bool, str]:
    """Create and store a fresh code, then try to email it.

    Returns (delivered, code). delivered is False in dev mode / on SMTP failure.
    On failure the code is printed to the local server console as a fallback.
    """
    code = generate_email_code()
    now = models.utcnow()
    user.otp_hash = hash_password(code)
    user.otp_sent_at = now
    user.otp_expires_at = now + timedelta(seconds=CODE_TTL_SECONDS)
    user.otp_attempts = 0
    db.commit()

    delivered = send_login_code(user.email, code)
    if not delivered:
        _print_local_fallback_code(code)
    return delivered, code


def client_email_challenge_fields(delivered: bool, code: str = "") -> dict:
    """Fields safe to return for a normal (non-developer) email challenge.

    The code itself is only included when automated tests explicitly opt in
    with CHATAPP_SHOW_2FA_CODES. Normal clients must get it by email; the web
    and desktop UIs also gate display on code_never_expires, which only the
    developer test account sets.
    """
    show_code = bool(config.SHOW_2FA_CODES and not delivered and code)
    fields = {
        "delivered": delivered,
        "dev_mode": show_code,
        "delivery_failed": not delivered,
    }
    if show_code:
        fields["dev_code"] = code
    if not delivered:
        fields["hint"] = (
            "We couldn't send the email code. Check the ChatApp server console "
            "for a local fallback code, or try resending."
        )
    return fields


def check_email_code(user: models.User, db, code: str) -> None:
    """Validate a code and consume it on success. Raises ValueError(message)."""
    if not user.otp_hash:
        raise ValueError(GENERIC_INVALID)

    expires = _aware(user.otp_expires_at)
    if expires is None or datetime.now(timezone.utc) > expires:
        raise ValueError(GENERIC_INVALID)

    if (user.otp_attempts or 0) >= MAX_ATTEMPTS:
        raise ValueError(GENERIC_INVALID)

    if not verify_password((code or "").strip(), user.otp_hash):
        user.otp_attempts = (user.otp_attempts or 0) + 1
        if user.otp_attempts >= MAX_ATTEMPTS:
            # Locked out: allow requesting a fresh code immediately.
            user.otp_sent_at = models.utcnow() - timedelta(seconds=RESEND_COOLDOWN_SECONDS + 1)
        db.commit()
        raise ValueError(GENERIC_INVALID)

    # Success: one-time use.
    user.otp_hash = ""
    user.otp_expires_at = None
    user.otp_sent_at = None
    user.otp_attempts = 0
    db.commit()
