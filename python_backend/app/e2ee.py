"""End-to-end encryption support for private (DM) messages.

The server in this module is deliberately a *blind relay*:
  * it stores public identity/prekey material in a key directory;
  * it claims one-time prekeys atomically for senders;
  * it verifies Ed25519 signatures over public key material and envelope
    metadata (which proves possession of the sender's signing key);
  * it stores and forwards opaque Olm ciphertext envelopes.

It never receives private keys, plaintext DM text, per-message keys, or
anything from which plaintext can be derived.  The Double Ratchet itself is
provided by the audited Rust ``vodozemac`` implementation running as WASM in
the browser (Olm protocol); this module does not implement any cryptography
primitives or ratchet logic.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import os
import re
import threading
import time
from collections import deque
from datetime import datetime, timezone

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)
from cryptography.hazmat.primitives import serialization
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from . import config, models

E2EE_PROTOCOL = "olm_v1"
E2EE_VERSION = 1
E2EE_REQUIRED = True  # New private messages are always encrypted.

MAX_DEVICES_PER_USER = int(os.getenv("CHATAPP_E2EE_MAX_DEVICES", "10"))
MAX_OTK_PER_DEVICE = int(os.getenv("CHATAPP_E2EE_MAX_OTK", "100"))
MAX_ENVELOPES_PER_MESSAGE = 64
MAX_CIPHERTEXT_CHARS = 512 * 1024
MAX_BODY_CHARS = 512 * 1024
MAX_REPLY_ID = 64
CLAIM_RATE_LIMIT = int(os.getenv("CHATAPP_E2EE_CLAIM_RATE_LIMIT", "120"))
CLAIM_RATE_WINDOW_SECONDS = int(os.getenv("CHATAPP_E2EE_CLAIM_RATE_WINDOW", "60"))
_claim_events: dict[tuple[str, str], deque] = {}
_claim_lock = threading.Lock()

_DEVICE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{8,64}$")
_MESSAGE_ID_RE = re.compile(r"^[0-9a-f]{32}$")
_KEY_ID_RE = re.compile(r"^[A-Za-z0-9_+/=-]{1,96}$")
_B64_RE = re.compile(r"^[A-Za-z0-9+/]+={0,2}$")
_SENT_AT_RE = re.compile(r"^[0-9]{1,20}$")


class E2EEError(Exception):
    """A safe, client-visible validation/authorization failure."""

    def __init__(self, code: str, message: str, http_status: int = 400):
        super().__init__(message)
        self.code = code
        self.message = message
        self.http_status = http_status


def _utcnow_naive() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _iso(dt: datetime | None) -> str:
    if not dt:
        return ""
    if dt.tzinfo is None:
        return dt.strftime("%Y-%m-%dT%H:%M:%S.") + f"{dt.microsecond // 1000:03d}Z"
    dt = dt.astimezone(timezone.utc)
    return dt.strftime("%Y-%m-%dT%H:%M:%S.") + f"{dt.microsecond // 1000:03d}Z"


def e2ee_config() -> dict:
    return {
        "required": E2EE_REQUIRED,
        "version": E2EE_VERSION,
        "dm_protocol": E2EE_PROTOCOL,
        "protocols": [E2EE_PROTOCOL],
        "group_protocol": "mls",
        "group_status": "architecture_prepared_not_enabled",
        "ratchet": "Olm (vodozemac, Rust/WASM)",
        "directory_key": _directory_public_key_b64(),
        "algorithms": {
            "key_exchange": "X25519",
            "identity_signature": "Ed25519",
            "key_derivation": "HKDF-SHA256 (inside Olm)",
            "message_aead": "AES-256-CBC + HMAC-SHA256 (Olm wire format)",
            "password_hashing": "Argon2id",
        },
    }


def _directory_signing_key() -> Ed25519PrivateKey:
    """Server-side Ed25519 key for signed, revisioned device directories.

    By default it is deterministically derived from CHATAPP_SECRET; operators
    may pin a separate 32-byte base64 key via CHATAPP_E2EE_DIRECTORY_KEY.
    """
    configured = (os.environ.get("CHATAPP_E2EE_DIRECTORY_KEY") or "").strip()
    if configured:
        seed = _b64_bytes(configured, "CHATAPP_E2EE_DIRECTORY_KEY", exact=32)
    else:
        seed = hashlib.sha256(
            b"ChatApp-E2EE-Directory-Signing-Key-v1\n"
            + config.SECRET_KEY.encode("utf-8")
        ).digest()
    return Ed25519PrivateKey.from_private_bytes(seed)


def _directory_public_key_b64() -> str:
    raw = _directory_signing_key().public_key().public_bytes(
        serialization.Encoding.Raw,
        serialization.PublicFormat.Raw,
    )
    return base64.b64encode(raw).decode("ascii")


def directory_signing_payload(user_id: str, revision: int,
                              active_devices: list[dict],
                              revoked_device_ids: list[str]) -> str:
    """Canonical signed directory payload (must match web/e2ee.js)."""
    lines = [
        "ChatApp-E2EE-Directory-v1",
        str(user_id),
        str(int(revision)),
    ]
    for d in sorted(active_devices, key=lambda item: str(item.get("device_id") or "")):
        lines.append("\t".join([
            "device",
            str(d.get("device_id") or ""),
            str(d.get("identity_key") or ""),
            str(d.get("signing_key") or ""),
            str(int(d.get("key_version") or 1)),
            str(d.get("device_name") or ""),
            str(d.get("device_signature") or ""),
        ]))
    for revoked_id in sorted(str(x) for x in revoked_device_ids):
        lines.append("revoked\t" + revoked_id)
    return "\n".join(lines)


def directory_response(db: Session, user_id: str) -> dict:
    """Signed, revisioned public directory for a user (never claims prekeys)."""
    devices = list_devices(db, user_id, include_revoked=False)
    revoked = [
        row[0] for row in db.query(models.E2EEDevice.device_id).filter(
            models.E2EEDevice.user_id == user_id,
            models.E2EEDevice.revoked_at.isnot(None),
        ).all()
    ]
    user = db.query(models.User).filter(models.User.id == user_id).first()
    revision = int(getattr(user, "e2ee_directory_revision", 0) or 0) if user else 0
    payload = directory_signing_payload(user_id, revision, devices, revoked)
    signature = _directory_signing_key().sign(payload.encode("utf-8"))
    return {
        "user_id": user_id,
        "revision": revision,
        "devices": devices,
        "revoked_device_ids": sorted(revoked),
        "directory_key": _directory_public_key_b64(),
        "directory_signature": base64.b64encode(signature).decode("ascii"),
        "config": e2ee_config(),
    }


def _check_claim_rate_limit(claimer_user_id: str, target_user_id: str) -> None:
    if not claimer_user_id or CLAIM_RATE_LIMIT <= 0:
        return
    now = time.monotonic()
    cutoff = now - max(1, CLAIM_RATE_WINDOW_SECONDS)
    key = (claimer_user_id, target_user_id)
    with _claim_lock:
        events = _claim_events.setdefault(key, deque())
        while events and events[0] <= cutoff:
            events.popleft()
        if len(events) >= CLAIM_RATE_LIMIT:
            raise E2EEError(
                "RATE_LIMITED",
                "Too many encryption key requests. Wait a minute and try again.",
                429,
            )
        events.append(now)
        if len(_claim_events) > 4096:
            for stale in list(_claim_events.keys())[:1024]:
                if stale != key:
                    _claim_events.pop(stale, None)


# ---------------------------------------------------------------------------
# Canonical signing payloads (must match web/e2ee.js byte-for-byte)
# ---------------------------------------------------------------------------

def device_signing_payload(user_id: str, device_id: str,
                           identity_key: str, signing_key: str) -> str:
    return "\n".join([
        "ChatApp-E2EE-Device-v1",
        user_id,
        device_id,
        identity_key,
        signing_key,
    ])


def key_signing_payload(user_id: str, device_id: str, kind: str,
                        key_id: str, public_key: str) -> str:
    return "\n".join([
        "ChatApp-E2EE-Key-v1",
        user_id,
        device_id,
        kind,
        key_id,
        public_key,
    ])


def envelope_signing_payload(dm_id: str, message_id: str,
                             sender_user_id: str, sender_device_id: str,
                             recipient_user_id: str, recipient_device_id: str,
                             envelope_type: int, sent_at: str,
                             ciphertext: str) -> str:
    return "\n".join([
        "ChatApp-E2EE-Envelope-v1",
        E2EE_PROTOCOL,
        dm_id,
        message_id,
        sender_user_id,
        sender_device_id,
        recipient_user_id,
        recipient_device_id,
        str(int(envelope_type)),
        str(sent_at),
        ciphertext,
    ])


# ---------------------------------------------------------------------------
# Encoding / signature validation
# ---------------------------------------------------------------------------

def _b64_bytes(value, field: str, *, exact: int | None = None,
               allow_empty: bool = False) -> bytes:
    if not isinstance(value, str):
        raise E2EEError("INVALID_KEY", f"{field} must be a base64 string")
    if not value:
        if allow_empty:
            return b""
        raise E2EEError("INVALID_KEY", f"{field} is required")
    if len(value) > 2 * 1024 * 1024 or not _B64_RE.match(value):
        raise E2EEError("INVALID_KEY", f"{field} is not valid base64")
    padded = value + "=" * ((4 - len(value) % 4) % 4)
    try:
        raw = base64.b64decode(padded, validate=True)
    except (binascii.Error, ValueError):
        raise E2EEError("INVALID_KEY", f"{field} is not valid base64")
    if exact is not None and len(raw) != exact:
        raise E2EEError("INVALID_KEY", f"{field} must decode to {exact} bytes")
    return raw


def _verify_ed25519(public_key_b64: str, signature_b64: str,
                    payload: str, field: str) -> None:
    pk_raw = _b64_bytes(public_key_b64, f"{field} public key", exact=32)
    sig_raw = _b64_bytes(signature_b64, f"{field} signature", exact=64)
    try:
        Ed25519PublicKey.from_public_bytes(pk_raw).verify(
            sig_raw, payload.encode("utf-8")
        )
    except (InvalidSignature, ValueError):
        raise E2EEError("INVALID_SIGNATURE", f"{field} signature is invalid")


def _valid_device_id(value, field: str = "device_id") -> str:
    if not isinstance(value, str) or not _DEVICE_ID_RE.match(value):
        raise E2EEError("INVALID_DEVICE", f"Invalid {field}")
    return value


def _valid_key_id(value, field: str) -> str:
    if not isinstance(value, str) or not _KEY_ID_RE.match(value):
        raise E2EEError("INVALID_KEY", f"Invalid {field}")
    return value


# ---------------------------------------------------------------------------
# Device directory / prekeys
# ---------------------------------------------------------------------------

def device_to_dict(device: models.E2EEDevice, unclaimed_otk: int | None = None) -> dict:
    out = {
        "device_id": device.device_id,
        "user_id": device.user_id,
        "identity_key": device.identity_key,
        "signing_key": device.signing_key,
        "device_signature": device.device_signature or "",
        "device_name": device.device_name or "",
        "key_version": int(device.key_version or 1),
        "created_at": _iso(device.created_at),
        "updated_at": _iso(device.updated_at),
        "last_seen_at": _iso(device.last_seen_at),
        "revoked_at": _iso(device.revoked_at),
        "active": device.revoked_at is None,
        "has_fallback_key": bool(device.fallback_key),
    }
    if unclaimed_otk is not None:
        out["one_time_key_count"] = unclaimed_otk
    return out


def _bump_directory_revision(db: Session, user: models.User) -> int:
    revision = int(getattr(user, "e2ee_directory_revision", 0) or 0) + 1
    user.e2ee_directory_revision = revision
    db.flush()
    return revision


def register_device(db: Session, user: models.User, payload: dict,
                    auth_session_id: str = "") -> dict:
    """Register or refresh one of the current user's public device identities."""
    if not isinstance(payload, dict):
        raise E2EEError("INVALID_REQUEST", "Invalid device payload")
    device_id = _valid_device_id(payload.get("device_id"))
    identity_key = payload.get("identity_key")
    signing_key = payload.get("signing_key")
    device_signature = payload.get("device_signature")
    _b64_bytes(identity_key, "identity_key", exact=32)
    _b64_bytes(signing_key, "signing_key", exact=32)
    _verify_ed25519(
        signing_key, device_signature,
        device_signing_payload(user.id, device_id, identity_key, signing_key),
        "device",
    )
    device_name = (str(payload.get("device_name") or "")[:128]).strip()

    raw_otks = payload.get("one_time_keys")
    if raw_otks is None:
        raw_otks = []
    if not isinstance(raw_otks, list) or len(raw_otks) > MAX_OTK_PER_DEVICE:
        raise E2EEError("INVALID_KEY", f"one_time_keys must be a list of at most {MAX_OTK_PER_DEVICE} keys")
    otks: list[dict] = []
    seen_ids: set[str] = set()
    for item in raw_otks:
        if not isinstance(item, dict):
            raise E2EEError("INVALID_KEY", "Invalid one-time key entry")
        key_id = _valid_key_id(item.get("key_id"), "one_time_key.key_id")
        public_key = item.get("public_key")
        signature = item.get("signature")
        _b64_bytes(public_key, "one_time_key.public_key", exact=32)
        _verify_ed25519(
            signing_key, signature,
            key_signing_payload(user.id, device_id, "otk", key_id, public_key),
            "one_time_key",
        )
        if key_id in seen_ids:
            raise E2EEError("INVALID_KEY", "Duplicate one-time key id")
        seen_ids.add(key_id)
        otks.append({"key_id": key_id, "public_key": public_key, "signature": signature})

    fallback = payload.get("fallback_key")
    fallback_data: dict | None = None
    if fallback is not None:
        if not isinstance(fallback, dict):
            raise E2EEError("INVALID_KEY", "Invalid fallback key entry")
        f_key_id = _valid_key_id(fallback.get("key_id"), "fallback_key.key_id")
        f_public = fallback.get("public_key")
        f_sig = fallback.get("signature")
        _b64_bytes(f_public, "fallback_key.public_key", exact=32)
        _verify_ed25519(
            signing_key, f_sig,
            key_signing_payload(user.id, device_id, "fallback", f_key_id, f_public),
            "fallback_key",
        )
        fallback_data = {
            "key_id": f_key_id, "public_key": f_public, "signature": f_sig,
        }

    now = _utcnow_naive()
    device = db.query(models.E2EEDevice).filter(
        models.E2EEDevice.user_id == user.id,
        models.E2EEDevice.device_id == device_id,
    ).first()
    keys_changed = False
    directory_changed = False
    if device is None:
        active_count = db.query(models.E2EEDevice).filter(
            models.E2EEDevice.user_id == user.id,
            models.E2EEDevice.revoked_at.is_(None),
        ).count()
        if active_count >= MAX_DEVICES_PER_USER:
            raise E2EEError(
                "TOO_MANY_DEVICES",
                f"You can have at most {MAX_DEVICES_PER_USER} active encrypted devices. "
                "Revoke an old device first.",
                409,
            )
        device = models.E2EEDevice(
            user_id=user.id,
            device_id=device_id,
            identity_key=identity_key,
            signing_key=signing_key,
            device_signature=device_signature,
            device_name=device_name,
            key_version=1,
            created_at=now,
            updated_at=now,
            last_seen_at=now,
            auth_session_id=auth_session_id,
        )
        db.add(device)
        db.flush()
        directory_changed = True
    else:
        if device.revoked_at is not None:
            # Revocation is terminal for a device id: never clear revoked_at
            # or let a revoked device resurrect itself.
            raise E2EEError(
                "DEVICE_REVOKED",
                "This device has been permanently revoked. Register a new device id.",
                403,
            )
        if (device.identity_key != identity_key
                or device.signing_key != signing_key):
            keys_changed = True
            directory_changed = True
            device.key_version = int(device.key_version or 1) + 1
            db.query(models.E2EEOneTimeKey).filter(
                models.E2EEOneTimeKey.device_pk == device.id
            ).delete(synchronize_session=False)
            device.fallback_key_id = ""
            device.fallback_key = ""
            device.fallback_signature = ""
        if device.device_signature != device_signature:
            device.device_signature = device_signature
            directory_changed = True
        if device_name and device.device_name != device_name:
            device.device_name = device_name
            directory_changed = True
        # A key rotation is recorded without transferring the device's session
        # binding to whichever session performed the rotation (for example an
        # administrative API session); only the registering session stays tied
        # to the device. Unchanged re-registrations from a fresh login are
        # linked below like a normal device use.
        if auth_session_id and not keys_changed and device.auth_session_id != auth_session_id:
            device.auth_session_id = auth_session_id
        device.identity_key = identity_key
        device.signing_key = signing_key
        device.updated_at = now
        device.last_seen_at = now
        db.flush()

    if auth_session_id and not keys_changed:
        linked = db.query(models.E2EEDeviceSession).filter(
            models.E2EEDeviceSession.device_pk == device.id,
            models.E2EEDeviceSession.session_id == auth_session_id,
        ).first()
        if linked is None:
            db.add(models.E2EEDeviceSession(
                device_pk=device.id,
                session_id=auth_session_id,
            ))
    if directory_changed:
        _bump_directory_revision(db, user)

    if fallback_data is not None:
        device.fallback_key_id = fallback_data["key_id"]
        device.fallback_key = fallback_data["public_key"]
        device.fallback_signature = fallback_data["signature"]

    # Merge newly supplied public one-time keys. A retried upload of the same
    # key id is idempotent; reusing an id for a different key is rejected.
    for item in otks:
        existing = db.query(models.E2EEOneTimeKey).filter(
            models.E2EEOneTimeKey.device_pk == device.id,
            models.E2EEOneTimeKey.key_id == item["key_id"],
        ).first()
        if existing:
            if existing.public_key != item["public_key"]:
                raise E2EEError("INVALID_KEY", "One-time key id was reused with a different key")
            continue
        db.add(models.E2EEOneTimeKey(
            device_pk=device.id,
            key_id=item["key_id"],
            public_key=item["public_key"],
            signature=item["signature"],
        ))
    db.flush()

    # Keep the unclaimed pool bounded so a client that reconnects often cannot
    # grow the key table forever. Oldest unclaimed keys are pruned first.
    unclaimed = db.query(models.E2EEOneTimeKey).filter(
        models.E2EEOneTimeKey.device_pk == device.id,
        models.E2EEOneTimeKey.claimed_at.is_(None),
    ).order_by(models.E2EEOneTimeKey.created_at.asc(),
               models.E2EEOneTimeKey.id.asc()).all()
    overflow = len(unclaimed) - MAX_OTK_PER_DEVICE
    if overflow > 0:
        for row in unclaimed[:overflow]:
            db.delete(row)
    db.commit()
    db.refresh(device)
    count = db.query(models.E2EEOneTimeKey).filter(
        models.E2EEOneTimeKey.device_pk == device.id,
        models.E2EEOneTimeKey.claimed_at.is_(None),
    ).count()
    result = device_to_dict(device, count)
    result["keys_changed"] = keys_changed
    return result


def list_devices(db: Session, user_id: str, include_revoked: bool = False) -> list[dict]:
    q = db.query(models.E2EEDevice).filter(models.E2EEDevice.user_id == user_id)
    if not include_revoked:
        q = q.filter(models.E2EEDevice.revoked_at.is_(None))
    rows = q.order_by(models.E2EEDevice.created_at.asc()).all()
    out = []
    for d in rows:
        count = db.query(models.E2EEOneTimeKey).filter(
            models.E2EEOneTimeKey.device_pk == d.id,
            models.E2EEOneTimeKey.claimed_at.is_(None),
        ).count()
        out.append(device_to_dict(d, count))
    return out


def revoke_device(db: Session, user: models.User, device_id: str) -> dict:
    if not isinstance(device_id, str) or not device_id or len(device_id) > 64:
        raise E2EEError("INVALID_DEVICE", "Invalid device")
    device = db.query(models.E2EEDevice).filter(
        models.E2EEDevice.user_id == user.id,
        models.E2EEDevice.device_id == device_id,
    ).first()
    if not device:
        raise E2EEError("DEVICE_NOT_FOUND", "Device not found", 404)
    now = _utcnow_naive()
    if device.revoked_at is None:
        device.revoked_at = now
        device.updated_at = now
        device.fallback_key_id = ""
        device.fallback_key = ""
        device.fallback_signature = ""
        # Wipe every key/signature for the permanently revoked device. The
        # device id remains in the revoked tombstone directory forever.
        device.identity_key = ""
        device.signing_key = ""
        device.device_signature = ""
        device.device_name = ""
        db.query(models.E2EEOneTimeKey).filter(
            models.E2EEOneTimeKey.device_pk == device.id,
        ).delete(synchronize_session=False)
        _bump_directory_revision(db, user)
        # Terminate every login session that registered/used this E2EE device.
        session_ids = {
            row[0] for row in db.query(models.E2EEDeviceSession.session_id).filter(
                models.E2EEDeviceSession.device_pk == device.id
            ).all()
        }
        if device.auth_session_id:
            session_ids.add(device.auth_session_id)
        if session_ids:
            now_utc = models.utcnow()
            db.query(models.AuthSession).filter(
                models.AuthSession.id.in_(list(session_ids)),
                models.AuthSession.user_id == user.id,
                models.AuthSession.revoked_at.is_(None),
            ).update({"revoked_at": now_utc, "revoked_reason": "e2ee_device_revoked"},
                     synchronize_session=False)
            db.query(models.RefreshToken).filter(
                models.RefreshToken.session_id.in_(list(session_ids)),
                models.RefreshToken.revoked_at.is_(None),
            ).update({"revoked_at": now_utc}, synchronize_session=False)
        db.query(models.E2EEDeviceSession).filter(
            models.E2EEDeviceSession.device_pk == device.id
        ).delete(synchronize_session=False)
    else:
        session_ids = set()
    db.commit()
    return {
        "success": True,
        "device_id": device.device_id,
        "revoked_session_ids": sorted(session_ids),
    }


def _claim_one_otk(db: Session, device_pk: str, now: datetime,
                   claimed_by: str) -> dict | None:
    """Atomically claim one OTK, retrying on contention until the pool is empty.

    Two concurrent callers must never cause a false fallback while other
    unclaimed keys remain available.
    """
    for _ in range(1000):
        otk = db.query(models.E2EEOneTimeKey).filter(
            models.E2EEOneTimeKey.device_pk == device_pk,
            models.E2EEOneTimeKey.claimed_at.is_(None),
        ).order_by(models.E2EEOneTimeKey.created_at.asc(),
                   models.E2EEOneTimeKey.id.asc()).first()
        if otk is None:
            return None
        claimed = db.query(models.E2EEOneTimeKey).filter(
            models.E2EEOneTimeKey.id == otk.id,
            models.E2EEOneTimeKey.claimed_at.is_(None),
        ).update({
            "claimed_at": now,
            "claimed_by": claimed_by,
        }, synchronize_session=False)
        if claimed == 1:
            return {
                "key_id": otk.key_id,
                "public_key": otk.public_key,
                "signature": otk.signature,
                "is_fallback": False,
            }
        # Lost a race for this key: expire the stale identity-map entry and
        # try the next available key instead of incorrectly falling back.
        db.expire_all()
    return None


def claim_bundle(db: Session, target_user: models.User,
                 claimer_device_id: str = "",
                 target_device_id: str = "",
                 claim: bool = True,
                 claimer_user_id: str = "") -> dict:
    """Return device keys and, when requested, claim one OTK per target device.

    ``target_device_id`` claims only the device that actually needs a new Olm
    session; existing sessions never consume a prekey. ``claim=False`` returns
    the signed directory without touching the one-time-key pool.
    """
    if target_device_id:
        _valid_device_id(target_device_id, "target_device_id")
    if claim:
        _check_claim_rate_limit(claimer_user_id, target_user.id)
    q = db.query(models.E2EEDevice).filter(
        models.E2EEDevice.user_id == target_user.id,
        models.E2EEDevice.revoked_at.is_(None),
    )
    if target_device_id:
        q = q.filter(models.E2EEDevice.device_id == target_device_id)
    devices = q.order_by(models.E2EEDevice.created_at.asc()).all()
    if target_device_id and not devices:
        raise E2EEError("DEVICE_NOT_FOUND", "Target device not found", 404)
    now = _utcnow_naive()
    claimed_by = (claimer_device_id or "")[:64]
    out = []
    for device in devices:
        one_time_key = None
        if claim:
            one_time_key = _claim_one_otk(db, device.id, now, claimed_by)
            if one_time_key is None and device.fallback_key:
                one_time_key = {
                    "key_id": device.fallback_key_id,
                    "public_key": device.fallback_key,
                    "signature": device.fallback_signature,
                    "is_fallback": True,
                }
        out.append({
            "device_id": device.device_id,
            "identity_key": device.identity_key,
            "signing_key": device.signing_key,
            "device_signature": device.device_signature or "",
            "device_name": device.device_name or "",
            "key_version": int(device.key_version or 1),
            "one_time_key": one_time_key,
        })
    db.commit()
    directory = directory_response(db, target_user.id)
    return {
        "user_id": target_user.id,
        "devices": out,
        "directory_devices": directory["devices"],
        "revision": directory["revision"],
        "revoked_device_ids": directory["revoked_device_ids"],
        "directory_key": directory["directory_key"],
        "directory_signature": directory["directory_signature"],
        "config": e2ee_config(),
    }


# ---------------------------------------------------------------------------
# Encrypted DM envelope storage
# ---------------------------------------------------------------------------

def _dm_participant_ids(db: Session, dm_id: str) -> list[str]:
    return [r[0] for r in db.query(models.DMParticipant.user_id).filter(
        models.DMParticipant.dm_id == dm_id
    ).all()]


def store_encrypted_dm_message(db: Session, user: models.User, dm_id: str,
                               payload: dict) -> models.Message:
    """Validate and persist one encrypted DM message with per-device envelopes."""
    if not isinstance(payload, dict):
        raise E2EEError("INVALID_REQUEST", "Invalid message payload")
    dm = db.query(models.DM).filter(models.DM.id == dm_id).first()
    if not dm:
        raise E2EEError("DM_NOT_FOUND", "DM not found", 404)
    participants = _dm_participant_ids(db, dm_id)
    if user.id not in participants:
        raise E2EEError("FORBIDDEN", "Not a participant of this DM", 403)
    if dm.is_group:
        raise E2EEError(
            "GROUP_E2EE_UNSUPPORTED",
            "Encrypted group messages are not enabled yet (MLS integration pending).",
            400,
        )

    protocol = str(payload.get("protocol") or "")
    if protocol != E2EE_PROTOCOL:
        raise E2EEError(
            "E2EE_REQUIRED",
            "Direct messages require end-to-end encryption (olm_v1). Update the app and retry.",
            400,
        )
    # Enforce that no server-visible plaintext or server-hosted attachment is
    # smuggled alongside an encrypted envelope.
    if str(payload.get("content") or "").strip():
        raise E2EEError("E2EE_INVALID", "Plaintext content is not allowed in an encrypted message.")
    if payload.get("attachment") or payload.get("attachments"):
        raise E2EEError(
            "E2EE_ATTACHMENT_UNSUPPORTED",
            "Encrypted attachments are not supported yet; send text instead.",
        )

    message_id = str(payload.get("message_id") or "")
    if not _MESSAGE_ID_RE.match(message_id):
        raise E2EEError("INVALID_MESSAGE_ID", "message_id must be 32 lowercase hex characters")
    if db.query(models.Message.id).filter(models.Message.id == message_id).first():
        raise E2EEError("REPLAY", "This message id has already been used.", 409)

    sender_device_id = _valid_device_id(payload.get("sender_device_id"), "sender_device_id")
    sender_device = db.query(models.E2EEDevice).filter(
        models.E2EEDevice.user_id == user.id,
        models.E2EEDevice.device_id == sender_device_id,
        models.E2EEDevice.revoked_at.is_(None),
    ).first()
    if not sender_device:
        raise E2EEError(
            "UNKNOWN_SENDER_DEVICE",
            "This device is not registered for encrypted messaging. Reload or re-register it.",
            403,
        )

    raw_sent_at = payload.get("sent_at")
    if isinstance(raw_sent_at, bool) or not isinstance(raw_sent_at, (str, int)):
        raise E2EEError("INVALID_MESSAGE", "sent_at is required")
    sent_at = str(raw_sent_at)
    if not _SENT_AT_RE.match(sent_at):
        raise E2EEError("INVALID_MESSAGE", "sent_at must be a millisecond timestamp string")

    reply_to = str(payload.get("reply_to") or "")
    if len(reply_to) > MAX_REPLY_ID:
        raise E2EEError("INVALID_MESSAGE", "Invalid reply target")
    if reply_to:
        replied = db.query(models.Message).filter(models.Message.id == reply_to).first()
        if not replied or replied.dm_id != dm_id:
            raise E2EEError("INVALID_REPLY", "Reply target is not in this conversation")

    raw_envelopes = payload.get("envelopes")
    if not isinstance(raw_envelopes, list) or not raw_envelopes:
        raise E2EEError("INVALID_ENVELOPE", "At least one encrypted envelope is required")
    if len(raw_envelopes) > MAX_ENVELOPES_PER_MESSAGE:
        raise E2EEError("INVALID_ENVELOPE", "Too many encrypted envelopes")

    active_devices = db.query(models.E2EEDevice).filter(
        models.E2EEDevice.user_id.in_(participants),
        models.E2EEDevice.revoked_at.is_(None),
    ).all()
    expected: dict[tuple[str, str], models.E2EEDevice] = {
        (d.user_id, d.device_id): d for d in active_devices
    }
    participants_without_devices = [
        pid for pid in participants
        if not any(d.user_id == pid for d in active_devices)
    ]
    if participants_without_devices or not active_devices:
        raise E2EEError(
            "NO_E2EE_DEVICES",
            "Everyone in this conversation needs to register an encryption device first.",
            409,
        )

    seen: set[tuple[str, str]] = set()
    envelopes: list[dict] = []
    for item in raw_envelopes:
        if not isinstance(item, dict):
            raise E2EEError("INVALID_ENVELOPE", "Invalid encrypted envelope")
        rec_user = str(item.get("recipient_user_id") or "")
        rec_device = str(item.get("recipient_device_id") or "")
        if rec_user not in participants:
            raise E2EEError("INVALID_RECIPIENT", "Envelope recipient is not part of this conversation", 403)
        if not _DEVICE_ID_RE.match(rec_device):
            raise E2EEError("INVALID_ENVELOPE", "Invalid recipient device id")
        key = (rec_user, rec_device)
        if key not in expected:
            raise E2EEError(
                "STALE_DEVICE_LIST",
                "Your saved device keys are out of date. Refresh and try again.",
                409,
            )
        if key in seen:
            raise E2EEError("DUPLICATE_ENVELOPE", "Duplicate envelope for one recipient device")
        seen.add(key)

        env_type = item.get("type")
        if isinstance(env_type, bool) or not isinstance(env_type, int) or env_type not in (0, 1):
            raise E2EEError("INVALID_ENVELOPE", "Envelope type must be 0 (prekey) or 1 (normal)")
        body = item.get("body")
        if not isinstance(body, str) or not body or len(body) > MAX_CIPHERTEXT_CHARS:
            raise E2EEError("INVALID_ENVELOPE", "Invalid encrypted message body")
        _b64_bytes(body, "envelope.body", allow_empty=False)
        signature = item.get("signature")
        if not isinstance(signature, str) or len(signature) > 256:
            raise E2EEError("INVALID_SIGNATURE", "Envelope signature is required")
        _verify_ed25519(
            sender_device.signing_key, signature,
            envelope_signing_payload(
                dm_id, message_id, user.id, sender_device_id,
                rec_user, rec_device, env_type, sent_at, body,
            ),
            "envelope",
        )
        envelopes.append({
            "recipient_user_id": rec_user,
            "recipient_device_id": rec_device,
            "envelope_type": env_type,
            "ciphertext": body,
            "signature": signature,
        })

    if seen != set(expected.keys()):
        raise E2EEError(
            "STALE_DEVICE_LIST",
            "Your saved device keys are out of date. Refresh and try again.",
            409,
        )

    msg = models.Message(
        id=message_id,
        dm_id=dm_id,
        author_id=user.id,
        content="",
        reply_to_id=reply_to,
        protocol_version=1,
        sender_device_id=sender_device_id,
        e2ee_sent_at=sent_at,
    )
    db.add(msg)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise E2EEError("REPLAY", "This message id has already been used.", 409)
    for env in envelopes:
        db.add(models.E2EEMessageEnvelope(
            message_id=msg.id,
            recipient_user_id=env["recipient_user_id"],
            recipient_device_id=env["recipient_device_id"],
            sender_user_id=user.id,
            sender_device_id=sender_device_id,
            protocol=E2EE_PROTOCOL,
            envelope_type=env["envelope_type"],
            ciphertext=env["ciphertext"],
            signature=env["signature"],
        ))
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise E2EEError("REPLAY", "This message id has already been used.", 409)
    db.refresh(msg)
    return msg


def is_encrypted(msg: models.Message) -> bool:
    return int(getattr(msg, "protocol_version", 0) or 0) >= 1


__all__ = [
    "E2EE_PROTOCOL",
    "E2EE_VERSION",
    "E2EE_REQUIRED",
    "E2EEError",
    "e2ee_config",
    "device_signing_payload",
    "key_signing_payload",
    "envelope_signing_payload",
    "directory_signing_payload",
    "directory_response",
    "register_device",
    "list_devices",
    "revoke_device",
    "claim_bundle",
    "store_encrypted_dm_message",
    "is_encrypted",
    "device_to_dict",
]
