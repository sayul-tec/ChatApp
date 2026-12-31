from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import json
import secrets

from jose import jwt, JWTError
from passlib.context import CryptContext

from .config import SECRET_KEY, ALGORITHM, ACCESS_TOKEN_EXPIRE_MINUTES, REFRESH_TOKEN_EXPIRE_MINUTES

# Argon2id is the default for every new password, reset code and OTP hash.
# Legacy PBKDF2-SHA256 hashes remain verifiable and are upgraded on next login.
pwd_context = CryptContext(
    schemes=["argon2", "pbkdf2_sha256"],
    deprecated="auto",
    argon2__type="ID",
    argon2__time_cost=3,
    argon2__memory_cost=65536,
    argon2__parallelism=4,
)


def hash_password(password: str) -> str:
    return pwd_context.hash(password)


def verify_password(plain: str, hashed: str) -> bool:
    try:
        return pwd_context.verify(plain, hashed)
    except Exception:
        return False


def password_needs_rehash(hashed: str) -> bool:
    try:
        return pwd_context.needs_update(hashed)
    except Exception:
        return False


def _create_token(user_id: str, token_type: str, expires_minutes: int,
                  token_version: int = 0, session_id: str = "",
                  jti: str = "") -> str:
    now = datetime.now(timezone.utc)
    payload = {
        "sub": user_id,
        "type": token_type,
        "ver": int(token_version or 0),
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(minutes=expires_minutes)).timestamp()),
        "jti": jti or secrets.token_urlsafe(18),
    }
    if session_id:
        payload["sid"] = session_id
    return jwt.encode(payload, SECRET_KEY, algorithm=ALGORITHM)


def create_access_token(user_id: str, token_version: int = 0,
                        session_id: str = "") -> str:
    return _create_token(user_id, "access", ACCESS_TOKEN_EXPIRE_MINUTES,
                         token_version, session_id)


def create_refresh_token(user_id: str, token_version: int = 0,
                         session_id: str = "", jti: str = "") -> str:
    return _create_token(user_id, "refresh", REFRESH_TOKEN_EXPIRE_MINUTES,
                         token_version, session_id, jti)


def create_temp_token(user_id: str, token_version: int = 0) -> str:
    """Short-lived token issued between password login and 2FA code entry."""
    return _create_token(user_id, "2fa", 5, token_version)


def token_version_matches(payload: dict | None, user) -> bool:
    """True only for tokens issued for the user's current token version.

    Legacy tokens without a 'ver' claim are deliberately rejected.
    """
    if not payload or not user:
        return False
    version = payload.get("ver")
    try:
        expected = int(getattr(user, "token_version", 0) or 0)
    except (TypeError, ValueError):
        return False
    return type(version) is int and version == expected


def decode_token(token: str) -> dict | None:
    """Decode a JWT, returning the payload or None if invalid."""
    try:
        return jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
    except JWTError:
        return None


# ---------- Two-factor authentication (TOTP) ----------

def generate_totp_secret() -> str:
    import pyotp
    return pyotp.random_base32()


def totp_provisioning_uri(secret: str, username: str) -> str:
    import pyotp
    return pyotp.totp.TOTP(secret).provisioning_uri(name=username, issuer_name="ChatApp")


def verify_totp_code(secret: str, code: str) -> bool:
    if not secret or not code:
        return False
    code = code.strip().replace(" ", "").replace("-", "")
    if not code.isdigit():
        return False
    try:
        import pyotp
        return pyotp.TOTP(secret).verify(code, valid_window=1)
    except Exception:
        return False


def generate_backup_codes(count: int = 8) -> list[str]:
    """Human-friendly one-time backup codes like '3f9a-c2b1'."""
    return [f"{secrets.token_hex(2)}-{secrets.token_hex(2)}" for _ in range(count)]


def hash_backup_codes(codes: list[str]) -> str:
    return json.dumps([hash_password(c) for c in codes])


def verify_backup_code(stored_json: str, code: str) -> int:
    """Return the index of a matching unused backup code, or -1.

    Accepts the code with or without the dash, in any case, with spaces.
    """
    try:
        stored = json.loads(stored_json or "[]")
    except Exception:
        return -1

    compact = code.strip().lower().replace(" ", "")
    variants = {compact}
    if len(compact) == 9 and compact[4] == "-":
        variants.add(compact.replace("-", ""))
    if len(compact) == 8 and all(ch in "0123456789abcdef" for ch in compact):
        variants.add(compact[:4] + "-" + compact[4:])

    for index, hashed in enumerate(stored):
        for variant in variants:
            if verify_password(variant, hashed):
                return index
    return -1


def consume_backup_code(stored_json: str, index: int) -> str:
    try:
        stored = json.loads(stored_json or "[]")
    except Exception:
        stored = []
    if 0 <= index < len(stored):
        stored.pop(index)
    return json.dumps(stored)


# ---------- Two-factor authentication (email codes) ----------

def generate_email_code() -> str:
    """A random 6-digit login code, e.g. '042913'."""
    return f"{secrets.randbelow(1_000_000):06d}"


def mask_email(email: str) -> str:
    """'someone@gmail.com' -> 's***@gmail.com'."""
    try:
        name, domain = email.split("@", 1)
    except ValueError:
        return email
    if not name:
        return email
    return name[:1] + "***@" + domain


# ---------- Remembered devices (skip 2FA next time) ----------

def generate_device_token() -> str:
    """Long random token kept by the client to identify a trusted device."""
    return secrets.token_urlsafe(32)


def hash_device_token(token: str) -> str:
    import hashlib
    return hashlib.sha256((token or "").encode()).hexdigest()


def hash_ws_ticket(ticket: str) -> str:
    """Hash a short-lived WebSocket ticket before storing/looking it up."""
    return hmac.new(
        SECRET_KEY.encode("utf-8"),
        b"ws-ticket\n" + (ticket or "").encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


# ---------- Admin-generated one-time login codes ----------

LOGIN_CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ234567"  # no I/O/0/1
LOGIN_CODE_LENGTH = 12


def normalize_login_code(code: str) -> str:
    """Uppercase and strip separators/spaces from a one-time login code."""
    return "".join(
        ch for ch in str(code or "").upper()
        if ("A" <= ch <= "Z") or ("0" <= ch <= "9")
    )


def generate_login_code() -> str:
    """Human-friendly 12-character code (60 bits), shown as XXXX-XXXX-XXXX."""
    raw = "".join(secrets.choice(LOGIN_CODE_ALPHABET) for _ in range(LOGIN_CODE_LENGTH))
    return f"{raw[:4]}-{raw[4:8]}-{raw[8:]}"


def hash_login_code(code: str) -> str:
    """Keyed hash so a database copy alone cannot test candidate codes."""
    normalized = normalize_login_code(code)
    return hmac.new(
        SECRET_KEY.encode("utf-8"), normalized.encode("ascii"), hashlib.sha256
    ).hexdigest()
