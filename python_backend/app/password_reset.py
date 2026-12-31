"""Emailed one-time codes for the "Forgot password?" flow."""
from datetime import datetime, timedelta, timezone

from . import config, models
from .emailer import send_password_reset_code
from .security import generate_email_code, hash_password, verify_password

RESEND_COOLDOWN_SECONDS = 30
MAX_ATTEMPTS = 5
GENERIC_INVALID = "Invalid or expired reset code"


def _aware(dt: datetime | None) -> datetime | None:
    """SQLite returns naive datetimes; they are stored in UTC."""
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


def perform_dummy_hash() -> None:
    """Spend the same password/code-hash work for non-issuing forgot replies.

    This reduces the timing difference between a registered and an absent or
    recently-throttled email. Email delivery time is external and cannot be
    made strictly constant here.
    """
    hash_password(generate_email_code())


def latest_code(db, user: models.User) -> models.PasswordResetCode | None:
    return (db.query(models.PasswordResetCode)
            .filter(models.PasswordResetCode.user_id == user.id)
            .order_by(models.PasswordResetCode.created_at.desc())
            .first())


def recently_issued(db, user: models.User) -> bool:
    """True when a reset email was sent less than the cooldown ago."""
    row = latest_code(db, user)
    if not row:
        return False
    created = _aware(row.created_at)
    if created is None:
        return False
    return (datetime.now(timezone.utc) - created).total_seconds() < RESEND_COOLDOWN_SECONDS


def normalize_reset_code(code: str) -> str:
    raw = str(code or "").strip()
    compact = "".join(ch for ch in raw if ch not in " -")
    if len(compact) != 6 or not compact.isdigit():
        return ""
    return compact


def issue_reset_code(user: models.User, db, requested_ip: str = "") -> tuple[bool, str]:
    """Create and store a fresh reset code, then try to email it.

    Returns (delivered, code). delivered is False in dev mode / on SMTP failure.
    """
    code = generate_email_code()
    now = models.utcnow()
    # Only the newest code is valid.
    db.query(models.PasswordResetCode).filter(
        models.PasswordResetCode.user_id == user.id
    ).delete(synchronize_session=False)
    row = models.PasswordResetCode(
        user_id=user.id,
        code_hash=hash_password(code),
        token_version=int(user.token_version or 0),
        created_at=now,
        expires_at=now + timedelta(minutes=config.PASSWORD_RESET_CODE_TTL_MINUTES),
        attempts=0,
        requested_ip=(requested_ip or "")[:64],
    )
    db.add(row)
    db.commit()

    delivered = send_password_reset_code(
        user.email, code, config.PASSWORD_RESET_CODE_TTL_MINUTES
    )
    return delivered, code


def validate_reset_code(user: models.User, db, code: str) -> models.PasswordResetCode:
    """Check a reset code and return its row. Raises ValueError(message)."""
    row = latest_code(db, user)
    if not row or row.used_at is not None:
        raise ValueError(GENERIC_INVALID)
    if int(row.token_version or 0) != int(user.token_version or 0):
        raise ValueError(GENERIC_INVALID)

    now = datetime.now(timezone.utc)
    expires = _aware(row.expires_at)
    if expires is None or now >= expires:
        raise ValueError(GENERIC_INVALID)
    if (row.attempts or 0) >= MAX_ATTEMPTS:
        raise ValueError(GENERIC_INVALID)

    normalized = normalize_reset_code(code)
    if not normalized or not verify_password(normalized, row.code_hash):
        row.attempts = int(row.attempts or 0) + 1
        db.commit()
        if row.attempts >= MAX_ATTEMPTS:
            raise ValueError(GENERIC_INVALID)
        raise ValueError(GENERIC_INVALID)
    return row


def consume_and_reset(
    user: models.User,
    db,
    row: models.PasswordResetCode,
    new_password: str,
) -> bool:
    """Atomically spend the code, change the password and revoke old sessions."""
    now = models.utcnow()
    new_hash = hash_password(new_password)
    consumed = (db.query(models.PasswordResetCode)
                .filter(models.PasswordResetCode.id == row.id,
                        models.PasswordResetCode.user_id == user.id,
                        models.PasswordResetCode.used_at.is_(None))
                .update({"used_at": now}, synchronize_session=False))
    if consumed != 1:
        db.rollback()
        return False

    user.password_hash = new_hash
    # Invalidate every access/refresh/2FA token, forget remembered devices,
    # and clear any outstanding codes/tokens.
    user.token_version = int(user.token_version or 0) + 1
    user.sudo_until = None
    user.otp_hash = ""
    user.otp_expires_at = None
    user.otp_sent_at = None
    user.otp_attempts = 0
    db.query(models.TrustedDevice).filter(
        models.TrustedDevice.user_id == user.id
    ).delete(synchronize_session=False)
    db.query(models.LoginCode).filter(
        models.LoginCode.user_id == user.id,
        models.LoginCode.used_at.is_(None),
        models.LoginCode.revoked_at.is_(None),
    ).update({
        "revoked_at": now,
        "revoked_by": "password_reset",
    }, synchronize_session=False)
    db.query(models.PasswordResetCode).filter(
        models.PasswordResetCode.user_id == user.id,
        models.PasswordResetCode.id != row.id,
    ).delete(synchronize_session=False)
    db.commit()
    return True
