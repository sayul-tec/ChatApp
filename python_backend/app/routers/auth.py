from datetime import datetime, timedelta, timezone
import secrets

from fastapi import APIRouter, Depends, Header, HTTPException, status, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..database import get_db
from ..defaults import ensure_public_server
from ..deps import get_current_user, get_auth_context
from ..ip_utils import capture_user_ip
from ..ws_manager import manager
from .. import community as community_programs
from .. import auth_abuse as abuse
from .. import config, models, serializers, twofa_email, password_reset, sudo as sudo_mod
from ..security import (
    hash_password, verify_password, password_needs_rehash,
    create_access_token, create_refresh_token, decode_token,
    create_temp_token, token_version_matches, verify_totp_code, verify_backup_code,
    consume_backup_code, mask_email, generate_device_token, hash_device_token,
    normalize_login_code, hash_login_code, hash_ws_ticket,
)

router = APIRouter(prefix="/auth", tags=["auth"])


class RegisterRequest(BaseModel):
    username: str = Field(min_length=2, max_length=32)
    email: EmailStr
    password: str = Field(min_length=6, max_length=128)


class LoginRequest(BaseModel):
    username: str
    password: str
    trusted_token: str = ""


class LoginCodeRequest(BaseModel):
    code: str = Field(min_length=1, max_length=64)


class ForgotPasswordRequest(BaseModel):
    email: EmailStr


class ResetPasswordRequest(BaseModel):
    email: EmailStr
    code: str = Field(min_length=1, max_length=32)
    new_password: str = Field(min_length=6, max_length=128)


class RefreshRequest(BaseModel):
    refresh_token: str


class LogoutRequest(BaseModel):
    refresh_token: str = ""


class TwoFactorLoginRequest(BaseModel):
    temp_token: str
    code: str
    remember: bool = False
    device_name: str = ""


class ResendRequest(BaseModel):
    temp_token: str


class SudoVerifyRequest(BaseModel):
    code: str = ""


DEVICE_REMEMBER_DAYS = 30

# Used only to equalize verification cost when a login username does not exist,
# so timing is not a practical account-enumeration oracle. This is a random
# throwaway password hash, not a credential for any account.
_DUMMY_PASSWORD_HASH = hash_password(secrets.token_urlsafe(32))


def _verify_unknown_password(password: str) -> None:
    verify_password(password or "", _DUMMY_PASSWORD_HASH)


def _temp_token_subject(token: str) -> tuple[dict | None, str]:
    """Return (payload, limiter account key) for a 2FA temp token."""
    payload = decode_token(token)
    if not payload or payload.get("type") != "2fa":
        return payload, "invalid-token"
    subject = payload.get("sub")
    if not isinstance(subject, str) or not subject:
        return payload, "invalid-token"
    return payload, subject


def _as_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _issue_token_pair(db: Session, user: models.User,
                      session: models.AuthSession) -> tuple[str, str]:
    """Issue a new access/refresh pair for one live login session."""
    token_version = int(user.token_version or 0)
    jti = secrets.token_urlsafe(32)
    refresh_token = create_refresh_token(
        user.id, token_version, session.id, jti,
    )
    now = models.utcnow()
    db.add(models.RefreshToken(
        id=jti,
        session_id=session.id,
        user_id=user.id,
        created_at=now,
        expires_at=now + timedelta(minutes=config.REFRESH_TOKEN_EXPIRE_MINUTES),
    ))
    access_token = create_access_token(user.id, token_version, session.id)
    return access_token, refresh_token


def _revoke_session(db: Session, session: models.AuthSession,
                    reason: str = "revoked") -> None:
    now = models.utcnow()
    if session.revoked_at is None:
        session.revoked_at = now
        session.revoked_reason = reason[:64]
    db.query(models.RefreshToken).filter(
        models.RefreshToken.session_id == session.id,
        models.RefreshToken.revoked_at.is_(None),
    ).update({"revoked_at": now}, synchronize_session=False)


def _revoke_all_sessions(db: Session, user_id: str, reason: str) -> None:
    now = models.utcnow()
    db.query(models.AuthSession).filter(
        models.AuthSession.user_id == user_id,
        models.AuthSession.revoked_at.is_(None),
    ).update({"revoked_at": now, "revoked_reason": reason[:64]},
             synchronize_session=False)
    db.query(models.RefreshToken).filter(
        models.RefreshToken.user_id == user_id,
        models.RefreshToken.revoked_at.is_(None),
    ).update({"revoked_at": now}, synchronize_session=False)


def _auth_payload(db: Session, user: models.User,
                  trusted_token: str = "") -> dict:
    token_version = int(user.token_version or 0)
    now = models.utcnow()
    session = models.AuthSession(
        user_id=user.id,
        token_version=token_version,
        created_at=now,
        last_used_at=now,
        expires_at=now + timedelta(minutes=config.REFRESH_TOKEN_EXPIRE_MINUTES),
    )
    db.add(session)
    db.flush()
    access_token, refresh_token = _issue_token_pair(db, user, session)
    db.commit()
    payload = {
        "access_token": access_token,
        "refresh_token": refresh_token,
        "token_type": "bearer",
        "user": serializers.user_to_dict(user),
        # Lets the client know whether the 20-minute confirmation window is
        # open (a 2FA login opens it; a trusted-device login does not).
        "sudo_until": sudo_mod.sudo_until_iso(user),
    }
    if trusted_token:
        payload["trusted_token"] = trusted_token
    return payload


def _trusted_device_ok(db: Session, user: models.User, token: str) -> bool:
    """True when 'token' belongs to a live remembered device for this user."""
    if not token:
        return False
    row = db.query(models.TrustedDevice).filter(
        models.TrustedDevice.user_id == user.id,
        models.TrustedDevice.token_hash == hash_device_token(token),
    ).first()
    if not row:
        return False
    expires = row.expires_at
    if expires and expires.tzinfo is None:
        expires = expires.replace(tzinfo=timezone.utc)
    if expires and datetime.now(timezone.utc) > expires:
        return False
    row.last_used_at = models.utcnow()
    db.commit()
    return True


def _remember_device(db: Session, user: models.User, name: str = "") -> str:
    token = generate_device_token()
    db.add(models.TrustedDevice(
        user_id=user.id,
        token_hash=hash_device_token(token),
        name=(name or "").strip()[:64],
        expires_at=models.utcnow() + timedelta(days=DEVICE_REMEMBER_DAYS),
    ))
    db.commit()
    return token


def _finish_two_factor(db: Session, user: models.User, remember: bool, device_name: str = "") -> dict:
    """Shared success path for both 2FA methods: opens the sudo window too."""
    user.last_seen = models.utcnow()
    sudo_mod.open_window(user)
    db.commit()
    device_token = _remember_device(db, user, device_name) if remember else ""
    return _auth_payload(db, user, device_token)


@router.post("/register")
def register(body: RegisterRequest, request: Request, db: Session = Depends(get_db)):
    username = body.username.strip()
    email = abuse.normalize_email(str(body.email))
    ip = abuse.client_ip(request)
    attempt = abuse.enforce_begin(db, abuse.register_rules(username, email, ip))

    # Always hash before touching uniqueness checks: conflicts take the same
    # expensive path as successful registrations and return one generic error.
    password_hash = hash_password(body.password)
    conflict = (
        db.query(models.User).filter(
            func.lower(models.User.username) == username.casefold()
        ).first()
        or db.query(models.User).filter(func.lower(models.User.email) == email).first()
    )
    if conflict:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=abuse.GENERIC_REGISTRATION_ERROR,
        )

    user = models.User(
        username=username,
        email=email,
        password_hash=password_hash,
    )
    db.add(user)
    try:
        db.commit()
    except IntegrityError:
        # Handles a concurrent duplicate registration without leaking which
        # identifier collided.
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=abuse.GENERIC_REGISTRATION_ERROR,
        )
    db.refresh(user)
    capture_user_ip(db, user, request.headers,
                    request.client.host if request.client else "")
    abuse.enforce_success(db, attempt)

    # New accounts land in the shared room right away, so friends can
    # chat together without swapping invites.
    try:
        ensure_public_server(db)
        community_programs.sync_early_member_badges(db)
    except Exception:
        pass

    return _auth_payload(db, user)


@router.post("/login")
def login(body: LoginRequest, request: Request, db: Session = Depends(get_db)):
    ip = abuse.client_ip(request)
    account_key = abuse.normalize_identifier(body.username)
    attempt = abuse.enforce_begin(db, abuse.login_rules(account_key, ip))
    user = db.query(models.User).filter(models.User.username == body.username.strip()).first()
    if not user:
        _verify_unknown_password(body.password)
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=abuse.GENERIC_LOGIN_ERROR)
    if not verify_password(body.password, user.password_hash):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=abuse.GENERIC_LOGIN_ERROR)
    if user.deactivated:
        # Same generic response as bad credentials; do not expose account state.
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=abuse.GENERIC_LOGIN_ERROR)
    # Transparently upgrade old PBKDF2 hashes to Argon2id on successful login.
    if password_needs_rehash(user.password_hash):
        user.password_hash = hash_password(body.password)
        db.commit()

    capture_user_ip(db, user, request.headers,
                    request.client.host if request.client else "")
    # Password proof succeeded: clear progressive failure counters for this
    # identity before any 2FA/remembered-device branch.
    abuse.enforce_success(db, attempt)

    # Remembered device? Straight in, no 2FA code needed.
    if _trusted_device_ok(db, user, body.trusted_token):
        user.last_seen = models.utcnow()
        db.commit()
        return _auth_payload(db, user)

    # If 2FA is enabled, stop here and ask for a code
    if user.totp_enabled:
        return {"requires_2fa": True, "method": "totp",
                "temp_token": create_temp_token(user.id, user.token_version)}

    if user.email_2fa_enabled:
        if twofa_email.seconds_since_sent(user) < twofa_email.RESEND_COOLDOWN_SECONDS:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=abuse.GENERIC_RATE_LIMIT,
                headers={"Retry-After": str(twofa_email.RESEND_COOLDOWN_SECONDS)},
            )
        delivered, code = twofa_email.issue_email_code(user, db)
        return {
            "requires_2fa": True,
            "method": "email",
            "temp_token": create_temp_token(user.id, user.token_version),
            "masked_email": mask_email(user.email),
            **twofa_email.client_email_challenge_fields(delivered, code),
        }

    user.last_seen = models.utcnow()
    db.commit()
    return _auth_payload(db, user)


@router.post("/login/code")
def login_with_code(body: LoginCodeRequest, request: Request,
                    db: Session = Depends(get_db)):
    """Redeem a single-use superadmin-generated code for the target account."""
    invalid = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid or expired one-time code",
    )
    normalized = normalize_login_code(body.code)
    ip = abuse.client_ip(request)
    attempt = abuse.enforce_begin(db, abuse.login_code_rules(normalized, ip))
    if len(normalized) != 12:
        raise invalid

    now = datetime.now(timezone.utc)
    row = db.query(models.LoginCode).filter(
        models.LoginCode.code_hash == hash_login_code(normalized)
    ).first()
    if not row or row.used_at is not None or row.revoked_at is not None:
        raise invalid
    expires = _as_utc(row.expires_at)
    if expires is None or expires <= now:
        raise invalid

    target = db.query(models.User).filter(models.User.id == row.user_id).first()
    if not target or target.deactivated or target.is_bot:
        raise invalid
    if int(row.token_version or 0) != int(target.token_version or 0):
        raise invalid

    audit_ip = ip[:64]
    consumed = (db.query(models.LoginCode)
                .filter(models.LoginCode.id == row.id,
                        models.LoginCode.used_at.is_(None),
                        models.LoginCode.revoked_at.is_(None))
                .update({"used_at": now, "used_ip": audit_ip},
                        synchronize_session=False))
    if consumed != 1:
        db.rollback()
        raise invalid

    # Spending one code invalidates any other unused code for this account.
    db.query(models.LoginCode).filter(
        models.LoginCode.user_id == target.id,
        models.LoginCode.id != row.id,
        models.LoginCode.used_at.is_(None),
        models.LoginCode.revoked_at.is_(None),
    ).update({"revoked_at": now, "revoked_by": "login_used"},
             synchronize_session=False)

    audit = models.AdminAction(
        admin_id=row.created_by,
        admin_username=row.created_by_username,
        action="login_with_code",
        target=target.username[:160],
        detail=f"code={row.id}",
    )
    db.add(audit)
    target.sudo_until = None
    target.last_seen = models.utcnow()
    db.commit()
    abuse.enforce_success(db, attempt)
    try:
        capture_user_ip(db, target, request.headers, ip)
    except Exception:
        pass
    return _auth_payload(db, target)


@router.post("/login/2fa")
def login_two_factor(body: TwoFactorLoginRequest, request: Request,
                     db: Session = Depends(get_db)):
    payload, limiter_account = _temp_token_subject(body.temp_token)
    ip = abuse.client_ip(request)
    attempt = abuse.enforce_begin(
        db, abuse.two_factor_rules(limiter_account, ip),
    )
    invalid = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail=abuse.GENERIC_VERIFICATION_ERROR,
    )
    if not payload or payload.get("type") != "2fa":
        raise invalid

    user = db.query(models.User).filter(models.User.id == payload.get("sub")).first()
    if not user or not token_version_matches(payload, user):
        raise invalid
    if not user.totp_enabled:
        raise invalid

    code = (body.code or "").strip()
    verified = verify_totp_code(user.totp_secret, code)

    if not verified:
        # Try a single-use backup code
        idx = verify_backup_code(user.backup_codes, code)
        if idx >= 0:
            verified = True
            user.backup_codes = consume_backup_code(user.backup_codes, idx)
            db.commit()

    if not verified:
        raise invalid

    result = _finish_two_factor(db, user, body.remember, body.device_name)
    abuse.enforce_success(db, attempt)
    return result


@router.post("/login/email/verify")
def login_email_verify(body: TwoFactorLoginRequest, request: Request,
                       db: Session = Depends(get_db)):
    payload, limiter_account = _temp_token_subject(body.temp_token)
    ip = abuse.client_ip(request)
    attempt = abuse.enforce_begin(
        db, abuse.email_verify_rules(limiter_account, ip),
    )
    invalid = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail=abuse.GENERIC_VERIFICATION_ERROR,
    )
    if not payload or payload.get("type") != "2fa":
        raise invalid

    user = db.query(models.User).filter(models.User.id == payload.get("sub")).first()
    if not user or not token_version_matches(payload, user):
        raise invalid
    if not user.email_2fa_enabled:
        raise invalid

    try:
        twofa_email.check_email_code(user, db, body.code)
    except ValueError:
        raise invalid

    result = _finish_two_factor(db, user, body.remember, body.device_name)
    abuse.enforce_success(db, attempt)
    return result


@router.post("/login/email/resend")
def login_email_resend(body: ResendRequest, request: Request,
                       db: Session = Depends(get_db)):
    payload, limiter_account = _temp_token_subject(body.temp_token)
    ip = abuse.client_ip(request)
    abuse.enforce_begin(db, abuse.email_resend_rules(limiter_account, ip))
    invalid = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail=abuse.GENERIC_VERIFICATION_ERROR,
    )
    if not payload or payload.get("type") != "2fa":
        raise invalid

    user = db.query(models.User).filter(models.User.id == payload.get("sub")).first()
    if not user or not token_version_matches(payload, user):
        raise invalid
    if not user.email_2fa_enabled:
        raise invalid

    if twofa_email.seconds_since_sent(user) < twofa_email.RESEND_COOLDOWN_SECONDS:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=abuse.GENERIC_RATE_LIMIT,
            headers={"Retry-After": str(twofa_email.RESEND_COOLDOWN_SECONDS)},
        )

    delivered, code = twofa_email.issue_email_code(user, db)
    return {
        "sent": True,
        "masked_email": mask_email(user.email),
        **twofa_email.client_email_challenge_fields(delivered, code),
    }


# ---------- Forgot password (emailed one-time code) ----------

@router.post("/password/forgot")
def forgot_password(body: ForgotPasswordRequest, request: Request,
                    db: Session = Depends(get_db)):
    """Email a single-use reset code. The response is generic to avoid
    revealing whether an email address belongs to an account."""
    email = abuse.normalize_email(str(body.email))
    ip = abuse.client_ip(request)
    abuse.enforce_begin(db, abuse.password_forgot_rules(email, ip))
    payload = {
        "success": True,
        "sent": True,
        "message": (
            "If that email is registered, we sent a password reset code. "
            "Check your inbox."
        ),
    }
    user = db.query(models.User).filter(func.lower(models.User.email) == email).first()
    if not user or user.deactivated or user.is_bot or not user.email:
        password_reset.perform_dummy_hash()
        return payload
    if password_reset.recently_issued(db, user):
        password_reset.perform_dummy_hash()
        return payload

    delivered, code = password_reset.issue_reset_code(user, db, ip[:64])
    if config.SHOW_2FA_CODES and not delivered and code:
        payload.update({
            "dev_mode": True,
            "dev_code": code,
            "delivery_failed": True,
        })
    return payload


@router.post("/password/reset")
async def reset_password(body: ResetPasswordRequest, request: Request,
                         db: Session = Depends(get_db)):
    """Reset the password using the emailed one-time code."""
    email = abuse.normalize_email(str(body.email))
    ip = abuse.client_ip(request)
    attempt = abuse.enforce_begin(
        db, abuse.password_reset_rules(email, ip),
    )
    user = db.query(models.User).filter(func.lower(models.User.email) == email).first()
    invalid = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail=abuse.GENERIC_RESET_ERROR,
    )
    if not user or user.deactivated or user.is_bot:
        raise invalid

    try:
        row = password_reset.validate_reset_code(user, db, body.code)
    except ValueError:
        raise invalid

    if not password_reset.consume_and_reset(user, db, row, body.new_password):
        raise invalid

    _revoke_all_sessions(db, user.id, "password_reset")
    db.commit()
    abuse.enforce_success(db, attempt)

    try:
        capture_user_ip(db, user, request.headers, ip)
    except Exception:
        pass
    await manager.close_user(user.id, 4401, "Password reset")
    return {"success": True, "sessions_revoked": True}


@router.post("/refresh")
def refresh(body: RefreshRequest, db: Session = Depends(get_db)):
    invalid = HTTPException(status_code=status.HTTP_401_UNAUTHORIZED,
                            detail="Invalid refresh token")
    payload = decode_token(body.refresh_token)
    if not payload or payload.get("type") != "refresh":
        raise invalid
    sid = payload.get("sid")
    jti = payload.get("jti")
    if not isinstance(sid, str) or not sid or not isinstance(jti, str) or not jti:
        raise invalid

    user = db.query(models.User).filter(models.User.id == payload.get("sub")).first()
    if not user:
        raise invalid
    if not token_version_matches(payload, user):
        raise invalid
    if user.deactivated:
        raise invalid

    session = db.query(models.AuthSession).filter(
        models.AuthSession.id == sid,
        models.AuthSession.user_id == user.id,
    ).first()
    now_utc = datetime.now(timezone.utc)
    if (not session or session.revoked_at is not None
            or (_as_utc(session.expires_at) or now_utc) <= now_utc
            or int(session.token_version or 0) != int(user.token_version or 0)):
        raise invalid

    row = db.query(models.RefreshToken).filter(
        models.RefreshToken.id == jti,
        models.RefreshToken.session_id == sid,
        models.RefreshToken.user_id == user.id,
    ).first()
    if not row:
        raise invalid
    if row.used_at is not None or row.revoked_at is not None:
        # A previously rotated refresh token was replayed: assume theft and
        # terminate the whole login session.
        _revoke_session(db, session, "refresh_reuse")
        db.commit()
        raise invalid
    if (_as_utc(row.expires_at) or now_utc) <= now_utc:
        raise invalid

    new_jti = secrets.token_urlsafe(32)
    now = models.utcnow()
    rotated = db.query(models.RefreshToken).filter(
        models.RefreshToken.id == jti,
        models.RefreshToken.used_at.is_(None),
        models.RefreshToken.revoked_at.is_(None),
    ).update({"used_at": now, "replaced_by": new_jti}, synchronize_session=False)
    if rotated != 1:
        db.rollback()
        row = db.query(models.RefreshToken).filter(models.RefreshToken.id == jti).first()
        session = db.query(models.AuthSession).filter(models.AuthSession.id == sid).first()
        if row is not None and row.used_at is not None and session is not None:
            _revoke_session(db, session, "refresh_reuse")
            db.commit()
        raise invalid

    token_version = int(user.token_version or 0)
    refresh_token = create_refresh_token(user.id, token_version, session.id, new_jti)
    db.add(models.RefreshToken(
        id=new_jti,
        session_id=session.id,
        user_id=user.id,
        created_at=now,
        expires_at=now + timedelta(minutes=config.REFRESH_TOKEN_EXPIRE_MINUTES),
    ))
    session.last_used_at = now
    db.commit()
    return {
        "access_token": create_access_token(user.id, token_version, session.id),
        "refresh_token": refresh_token,
        "token_type": "bearer",
    }


# ---------- Remembered devices ("remember me") ----------

class RevokeAllDevicesRequest(BaseModel):
    keep_current: bool = False
    current_token: str = ""


class ReactivateStartRequest(BaseModel):
    username: str
    password: str


class ReactivateVerifyRequest(BaseModel):
    username: str
    password: str
    code: str = ""


def _device_to_dict(row: models.TrustedDevice, current_hash: str = "") -> dict:
    return {
        "id": row.id,
        "name": row.name or "",
        "created_at": serializers.to_iso(row.created_at),
        "last_used_at": serializers.to_iso(row.last_used_at),
        "expires_at": serializers.to_iso(row.expires_at),
        "is_current": bool(current_hash) and row.token_hash == current_hash,
    }


@router.get("/devices")
def list_devices(
    current_token: str = "",
    x_chatapp_device_token: str = Header("", alias="X-ChatApp-Device-Token"),
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """List remembered devices; pass the device's own trusted token to mark it.

    Current clients send the remembered-device token in the
    ``X-ChatApp-Device-Token`` header so it never appears in URL/access logs.
    The legacy ``current_token`` query parameter is still accepted for older
    clients; log redaction masks it and clients should migrate to the header.
    """
    raw_token = x_chatapp_device_token or current_token
    if len(raw_token) > 512:
        raw_token = ""
    rows = db.query(models.TrustedDevice).filter(
        models.TrustedDevice.user_id == user.id
    ).order_by(models.TrustedDevice.created_at.desc()).all()
    current_hash = hash_device_token(raw_token) if raw_token else ""
    return {"devices": [_device_to_dict(r, current_hash) for r in rows]}


@router.delete("/devices/{device_id}")
def revoke_device(
    device_id: str,
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Forget one device: it will be asked for a 2FA code at the next login."""
    row = db.query(models.TrustedDevice).filter(
        models.TrustedDevice.id == device_id,
        models.TrustedDevice.user_id == user.id,
    ).first()
    if not row:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Device not found")
    db.delete(row)
    db.commit()
    return {"success": True}


@router.post("/devices/revoke-all")
def revoke_all_devices(
    body: RevokeAllDevicesRequest,
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Forget every remembered device, optionally keeping this one."""
    query = db.query(models.TrustedDevice).filter(models.TrustedDevice.user_id == user.id)
    if body.keep_current and body.current_token:
        query = query.filter(models.TrustedDevice.token_hash != hash_device_token(body.current_token))
    revoked = query.delete(synchronize_session=False)
    db.commit()
    return {"success": True, "revoked": revoked}


# ---------- Reactivating a deactivated account ----------

def _find_reactivatable(db: Session, username: str, password: str) -> models.User:
    invalid = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail=abuse.GENERIC_LOGIN_ERROR,
    )
    user = db.query(models.User).filter(models.User.username == (username or "").strip()).first()
    if not user:
        _verify_unknown_password(password or "")
        raise invalid
    if not verify_password(password or "", user.password_hash):
        raise invalid
    # Do not reveal whether a valid password belongs to an active account.
    if not user.deactivated:
        raise invalid
    return user


def _resend_wait_error() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_429_TOO_MANY_REQUESTS,
        detail=abuse.GENERIC_RATE_LIMIT,
        headers={"Retry-After": str(twofa_email.RESEND_COOLDOWN_SECONDS)},
    )


@router.post("/reactivate/start")
def reactivate_start(body: ReactivateStartRequest, request: Request,
                     db: Session = Depends(get_db)):
    """Begin reactivation: prove identity with a 2FA code (TOTP or emailed)."""
    ip = abuse.client_ip(request)
    attempt = abuse.enforce_begin(db, abuse.reactivate_rules(body.username, ip))
    user = _find_reactivatable(db, body.username, body.password)
    if user.totp_enabled:
        db.rollback()
        abuse.enforce_success(db, attempt)
        return {"method": "totp"}
    if twofa_email.seconds_since_sent(user) < twofa_email.RESEND_COOLDOWN_SECONDS:
        db.rollback()
        abuse.enforce_success(db, attempt)
        raise _resend_wait_error()
    db.rollback()
    abuse.enforce_success(db, attempt)
    delivered, code = twofa_email.issue_email_code(user, db)
    return {
        "method": "email",
        "masked_email": mask_email(user.email),
        **twofa_email.client_email_challenge_fields(delivered, code),
    }


@router.post("/reactivate/verify")
def reactivate_verify(body: ReactivateVerifyRequest, request: Request,
                      db: Session = Depends(get_db)):
    """Finish reactivation: check the code, flip the account back on."""
    ip = abuse.client_ip(request)
    attempt = abuse.enforce_begin(db, abuse.reactivate_rules(body.username, ip))
    user = _find_reactivatable(db, body.username, body.password)
    invalid = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail=abuse.GENERIC_VERIFICATION_ERROR,
    )
    code = (body.code or "").strip()
    verified = False

    if user.totp_enabled:
        verified = verify_totp_code(user.totp_secret, code)
        if not verified:
            idx = verify_backup_code(user.backup_codes, code)
            if idx >= 0:
                verified = True
                user.backup_codes = consume_backup_code(user.backup_codes, idx)
    else:
        if not user.otp_hash:
            raise invalid
        try:
            twofa_email.check_email_code(user, db, code)
            verified = True
        except ValueError:
            raise invalid

    if not verified:
        raise invalid

    user.deactivated = False
    user.token_version = int(user.token_version or 0) + 1
    user.sudo_until = None
    # Fresh start: devices remembered before the deactivation must not skip
    # 2FA after it comes back.
    db.query(models.TrustedDevice).filter(models.TrustedDevice.user_id == user.id).delete(synchronize_session=False)
    _revoke_all_sessions(db, user.id, "reactivated")
    db.commit()
    abuse.enforce_success(db, attempt)
    return {"success": True}


# ---------- Sensitive-action confirmation (20-minute window) ----------

@router.post("/sudo/start")
def sudo_start(request: Request,
               user: models.User = Depends(get_current_user),
               db: Session = Depends(get_db)):
    """Tell the client which confirmation method to use (and email a code)."""
    if sudo_mod.has_sudo(user):
        return {"method": "open", "sudo_active": True, "sudo_until": sudo_mod.sudo_until_iso(user)}
    if user.totp_enabled:
        return {"method": "totp"}
    if user.email_2fa_enabled:
        ip = abuse.client_ip(request)
        abuse.enforce_begin(db, abuse.email_resend_rules(user.id, ip))
        if twofa_email.seconds_since_sent(user) < twofa_email.RESEND_COOLDOWN_SECONDS:
            raise _resend_wait_error()
        delivered, code = twofa_email.issue_email_code(user, db)
        return {
            "method": "email",
            "masked_email": mask_email(user.email),
            **twofa_email.client_email_challenge_fields(delivered, code),
        }
    return {"method": "password"}


@router.post("/sudo/verify")
def sudo_verify(
    body: SudoVerifyRequest,
    request: Request,
    user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Confirm identity once; sensitive actions stay unlocked for 20 minutes."""
    ip = abuse.client_ip(request)
    attempt = abuse.enforce_begin(db, abuse.secret_word_rules(user.id, ip))
    code = (body.code or "").strip()
    verified = False

    if user.totp_enabled:
        verified = verify_totp_code(user.totp_secret, code)
        if not verified:
            idx = verify_backup_code(user.backup_codes, code)
            if idx >= 0:
                verified = True
                user.backup_codes = consume_backup_code(user.backup_codes, idx)
    if not verified and user.email_2fa_enabled:
        if user.otp_hash:
            try:
                twofa_email.check_email_code(user, db, code)
                verified = True
            except ValueError:
                verified = False
    if not verified and not user.totp_enabled and not user.email_2fa_enabled:
        verified = verify_password(code, user.password_hash)

    if not verified:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=abuse.GENERIC_VERIFICATION_ERROR,
        )

    sudo_mod.open_window(user)
    db.commit()
    abuse.enforce_success(db, attempt)
    db.refresh(user)
    return {"success": True, "sudo_until": sudo_mod.sudo_until_iso(user)}


_optional_bearer = HTTPBearer(auto_error=False)


@router.post("/ws-ticket")
def ws_ticket(auth=Depends(get_auth_context), db: Session = Depends(get_db)):
    """Issue a short-lived, single-use ticket for the WebSocket handshake.

    JWTs are never placed in WebSocket URLs (where reverse proxies and access
    logs would record them).
    """
    user, payload = auth
    sid = str(payload.get("sid") or "")
    ticket = secrets.token_urlsafe(32)
    now = models.utcnow()
    db.add(models.WebSocketTicket(
        ticket_hash=hash_ws_ticket(ticket),
        user_id=user.id,
        session_id=sid,
        created_at=now,
        expires_at=now + timedelta(seconds=60),
    ))
    db.commit()
    return {"ticket": ticket, "expires_in": 60}


@router.post("/logout")
async def logout(
    body: LogoutRequest | None = None,
    credentials: HTTPAuthorizationCredentials | None = Depends(_optional_bearer),
    db: Session = Depends(get_db),
):
    """Revoke this login session (and its refresh tokens)."""
    tokens: list[str] = []
    if credentials and credentials.credentials:
        tokens.append(credentials.credentials)
    if body and body.refresh_token:
        tokens.append(body.refresh_token)

    revoked_sessions: list[tuple[str, str]] = []
    for token in tokens:
        payload = decode_token(token)
        if not payload or payload.get("type") not in ("access", "refresh"):
            continue
        sid = payload.get("sid")
        sub = payload.get("sub")
        if not isinstance(sid, str) or not isinstance(sub, str):
            continue
        session = db.query(models.AuthSession).filter(
            models.AuthSession.id == sid,
            models.AuthSession.user_id == sub,
        ).first()
        if session is None:
            continue
        _revoke_session(db, session, "logout")
        revoked_sessions.append((session.user_id, session.id))
    db.commit()

    for user_id, sid in revoked_sessions:
        close_session = getattr(manager, "close_session", None)
        if close_session is not None:
            await close_session(user_id, sid, 4401, "Logged out")
    return {"success": True}
