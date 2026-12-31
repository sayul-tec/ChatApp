"""FastAPI dependencies: current user extraction from Bearer token."""
from datetime import datetime, timezone

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from sqlalchemy.orm import Session

from .database import get_db
from .security import decode_token, token_version_matches
from . import models

bearer_scheme = HTTPBearer(auto_error=False)


def _utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def session_is_active(db: Session, session_id: str, user_id: str,
                      token_version: int | None = None) -> bool:
    """True only while the login session is live and matches the token version."""
    if not session_id:
        return False
    row = db.query(models.AuthSession).filter(
        models.AuthSession.id == session_id,
        models.AuthSession.user_id == user_id,
    ).first()
    if not row or row.revoked_at is not None:
        return False
    expires = _utc(row.expires_at)
    if expires is None or expires <= datetime.now(timezone.utc):
        return False
    if token_version is not None and int(row.token_version or 0) != int(token_version):
        return False
    return True


def get_auth_context(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    db: Session = Depends(get_db),
):
    if credentials is None or not credentials.credentials:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Not authenticated")

    payload = decode_token(credentials.credentials)
    if not payload or payload.get("type") != "access":
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid or expired token")

    user = db.query(models.User).filter(models.User.id == payload.get("sub")).first()
    if not user:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="User not found")
    if not token_version_matches(payload, user):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED,
                            detail="Session expired - please sign in again")
    if user.deactivated:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="This account has been deactivated")
    sid = payload.get("sid")
    if not isinstance(sid, str) or not session_is_active(
            db, sid, user.id, int(user.token_version or 0)):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED,
                            detail="Session expired - please sign in again")
    return user, payload


def get_current_user(auth=Depends(get_auth_context)) -> models.User:
    return auth[0]


def get_current_session_id(auth=Depends(get_auth_context)) -> str:
    return str(auth[1].get("sid") or "")


def get_user_from_token(token: str, db: Session) -> models.User | None:
    """Token -> user lookup usable outside request context."""
    payload = decode_token(token)
    if not payload or payload.get("type") != "access":
        return None
    user = db.query(models.User).filter(models.User.id == payload.get("sub")).first()
    if not user or user.deactivated or not token_version_matches(payload, user):
        return None
    sid = payload.get("sid")
    if not isinstance(sid, str) or not session_is_active(
            db, sid, user.id, int(user.token_version or 0)):
        return None
    return user


def validate_session_token(db: Session, user_id: str, session_id: str,
                           token_version: int) -> models.User | None:
    """Re-check a long-lived WebSocket's session after the handshake."""
    if not session_is_active(db, session_id, user_id, token_version):
        return None
    user = db.query(models.User).filter(models.User.id == user_id).first()
    if not user or user.deactivated:
        return None
    if not token_version_matches({"ver": token_version}, user):
        return None
    return user
