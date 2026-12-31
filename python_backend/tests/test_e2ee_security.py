"""Automated backend security tests for ChatApp end-to-end encryption.

SAFETY: this module always replaces CHATAPP_DATABASE_URL with a brand-new
temporary SQLite database BEFORE importing the application. It never opens the
live chat.db.
"""
from __future__ import annotations

import base64
import json
import os
import sqlite3
import sys
import tempfile
import uuid
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

TEST_DIR = Path(tempfile.mkdtemp(prefix="chatapp-e2ee-tests-"))
TEST_DB_PATH = TEST_DIR / "e2ee-test.db"
os.environ["CHATAPP_DATABASE_URL"] = f"sqlite:///{TEST_DB_PATH.as_posix()}"
os.environ["CHATAPP_SHOW_2FA_CODES"] = "1"
os.environ["CHATAPP_SECRET"] = "e2ee-test-secret-never-use-in-production"
os.environ["CHATAPP_E2EE_MAX_DEVICES"] = "3"

from app import e2ee, models, security  # noqa: E402
from app.database import SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402

API = "/api/v1"


def b64(raw: bytes) -> str:
    return base64.b64encode(raw).decode("ascii")


def b64d(text: str) -> bytes:
    return base64.b64decode(text)


class FakeDevice:
    """Test-only key holder. Sessions/ciphertext are opaque to the backend tests;
    real Olm crypto is exercised by the browser/vodozemac test script."""

    def __init__(self, device_id: str | None = None, name: str = "Test device"):
        self.device_id = device_id or ("dev-" + uuid.uuid4().hex[:16])
        self.signing = Ed25519PrivateKey.generate()
        self.signing_b64 = b64(self.signing.public_key().public_bytes(
            serialization.Encoding.Raw, serialization.PublicFormat.Raw))
        self.identity_b64 = b64(X25519PrivateKey.generate().public_key().public_bytes(
            serialization.Encoding.Raw, serialization.PublicFormat.Raw))
        self.name = name
        self._otk_counter = 0

    def sign(self, payload: str) -> str:
        return b64(self.signing.sign(payload.encode("utf-8")))

    def device_payload(self, user_id: str, otk_count: int = 2,
                       with_fallback: bool = True) -> dict:
        sig = self.sign(e2ee.device_signing_payload(
            user_id, self.device_id, self.identity_b64, self.signing_b64))
        payload = {
            "device_id": self.device_id,
            "identity_key": self.identity_b64,
            "signing_key": self.signing_b64,
            "device_signature": sig,
            "device_name": self.name,
            "one_time_keys": [],
        }
        for _ in range(otk_count):
            self._otk_counter += 1
            key_id = f"otk_{self._otk_counter:04d}"
            public = b64(X25519PrivateKey.generate().public_key().public_bytes(
                serialization.Encoding.Raw, serialization.PublicFormat.Raw))
            payload["one_time_keys"].append({
                "key_id": key_id,
                "public_key": public,
                "signature": self.sign(e2ee.key_signing_payload(
                    user_id, self.device_id, "otk", key_id, public)),
            })
        if with_fallback:
            key_id = f"fallback_{self._otk_counter:04d}"
            public = b64(X25519PrivateKey.generate().public_key().public_bytes(
                serialization.Encoding.Raw, serialization.PublicFormat.Raw))
            payload["fallback_key"] = {
                "key_id": key_id,
                "public_key": public,
                "signature": self.sign(e2ee.key_signing_payload(
                    user_id, self.device_id, "fallback", key_id, public)),
            }
        return payload

    def envelope(self, dm_id: str, message_id: str, sender_user_id: str,
                 recipient_user_id: str, recipient_device_id: str,
                 sent_at: str, body: str, env_type: int = 0) -> dict:
        sig = self.sign(e2ee.envelope_signing_payload(
            dm_id, message_id, sender_user_id, self.device_id,
            recipient_user_id, recipient_device_id, env_type, sent_at, body))
        return {
            "recipient_user_id": recipient_user_id,
            "recipient_device_id": recipient_device_id,
            "type": env_type,
            "body": body,
            "signature": sig,
        }


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


def register_user(client: TestClient, prefix: str = "user") -> dict:
    suffix = uuid.uuid4().hex[:10]
    username = f"{prefix}_{suffix}"
    password = "test-pass-123!"
    res = client.post(f"{API}/auth/register", json={
        "username": username,
        "email": f"{username}@example.com",
        "password": password,
    })
    assert res.status_code == 200, res.text
    data = res.json()
    return {
        "id": data["user"]["id"],
        "username": username,
        "password": password,
        "token": data["access_token"],
        "refresh": data["refresh_token"],
        "headers": {"Authorization": "Bearer " + data["access_token"]},
    }


def relogin(client: TestClient, user: dict) -> dict:
    res = client.post(f"{API}/auth/login", json={
        "username": user["username"], "password": user["password"],
    })
    assert res.status_code == 200, res.text
    data = res.json()
    user["token"] = data["access_token"]
    user["refresh"] = data["refresh_token"]
    user["headers"] = {"Authorization": "Bearer " + data["access_token"]}
    return user


def ws_connect(client: TestClient, user: dict):
    ticket = client.post(f"{API}/auth/ws-ticket", headers=user["headers"])
    assert ticket.status_code == 200, ticket.text
    return client.websocket_connect(
        "/ws", subprotocols=["chatapp.v1." + ticket.json()["ticket"]]
    )

def add_device(client: TestClient, user: dict, device: FakeDevice,
               otk_count: int = 3, with_fallback: bool = True) -> dict:
    res = client.post(f"{API}/e2ee/devices", headers=user["headers"],
                      json=device.device_payload(user["id"], otk_count, with_fallback))
    assert res.status_code == 200, res.text
    return res.json()


def make_dm(client: TestClient, a: dict, b: dict) -> str:
    res = client.post(f"{API}/dms", headers=a["headers"], json={"user_id": b["id"]})
    assert res.status_code == 200, res.text
    return res.json()["id"]


def fresh_body() -> str:
    return b64(os.urandom(64))


def valid_message_payload(sender: dict, sender_dev: FakeDevice, dm_id: str,
                          recipients: list[tuple[str, str]],
                          message_id: str | None = None,
                          reply_to: str = "", body_override: str | None = None) -> dict:
    message_id = message_id or uuid.uuid4().hex
    sent_at = "1790000000000"
    envelopes = []
    for idx, (recipient_user_id, recipient_device_id) in enumerate(recipients):
        body = body_override if body_override is not None else fresh_body()
        envelopes.append(sender_dev.envelope(
            dm_id, message_id, sender["id"], recipient_user_id,
            recipient_device_id, sent_at, body, 0 if idx == 0 else 1))
    return {
        "dm_id": dm_id,
        "protocol": e2ee.E2EE_PROTOCOL,
        "message_id": message_id,
        "sender_device_id": sender_dev.device_id,
        "sent_at": sent_at,
        "reply_to": reply_to,
        "envelopes": envelopes,
    }


def send_encrypted(client: TestClient, sender: dict, dm_id: str, payload: dict,
                   expect: int = 200):
    res = client.post(f"{API}/dms/{dm_id}/messages", headers=sender["headers"], json=payload)
    assert res.status_code == expect, f"{res.status_code}: {res.text}"
    return res.json()


def test_registration_signature_validation_and_public_directory(client):
    alice = register_user(client, "alice")
    bob = register_user(client, "bob")
    dev = FakeDevice(name="Alice Browser")
    payload = dev.device_payload(alice["id"], otk_count=2)
    res = client.post(f"{API}/e2ee/devices", headers=alice["headers"], json=payload)
    assert res.status_code == 200, res.text
    registered = res.json()["device"]
    assert registered["key_version"] == 1
    assert registered["one_time_key_count"] == 2
    assert registered["has_fallback_key"] is True

    # Forgery: a different device signature must be rejected.
    bad = dev.device_payload(alice["id"], otk_count=1)
    bad["device_name"] = "tampered"
    bad["device_signature"] = FakeDevice().sign(e2ee.device_signing_payload(
        alice["id"], dev.device_id, dev.identity_b64, dev.signing_b64))
    res = client.post(f"{API}/e2ee/devices", headers=alice["headers"], json=bad)
    assert res.status_code == 400
    assert "signature" in res.json()["detail"].lower()

    # A tampered one-time prekey signature must be rejected too.
    bad_otk = dev.device_payload(alice["id"], otk_count=1, with_fallback=False)
    bad_otk["one_time_keys"][0]["public_key"] = b64(os.urandom(32))
    res = client.post(f"{API}/e2ee/devices", headers=alice["headers"], json=bad_otk)
    assert res.status_code == 400

    # Directory is readable by another authenticated user, contains public
    # fields only and does not claim or expose private/prekey data.
    res = client.get(f"{API}/e2ee/users/{alice['id']}/devices", headers=bob["headers"])
    assert res.status_code == 200
    directory = res.json()
    assert len(directory["devices"]) == 1
    d = directory["devices"][0]
    assert d["device_id"] == dev.device_id
    assert d["identity_key"] == dev.identity_b64
    assert "one_time_key" not in d
    assert "private" not in json.dumps(directory).lower()
    assert directory["config"]["dm_protocol"] == "olm_v1"
    assert directory["config"]["group_protocol"] == "mls"
    assert directory["config"]["required"] is True

    # Unauthenticated access is denied.
    assert client.get(f"{API}/e2ee/users/{alice['id']}/devices").status_code == 401
    assert client.get(f"{API}/e2ee/devices").status_code == 401


def test_onetime_key_claim_is_fresh_and_falls_back(client):
    owner = register_user(client, "keys")
    requester = register_user(client, "claim")
    dev = FakeDevice()
    add_device(client, owner, dev, otk_count=2, with_fallback=True)

    bundles = []
    for _ in range(4):
        res = client.get(f"{API}/e2ee/users/{owner['id']}/bundle?device_id=requesterdev",
                         headers=requester["headers"])
        assert res.status_code == 200, res.text
        bundles.append(res.json()["devices"][0]["one_time_key"])

    assert bundles[0]["is_fallback"] is False
    assert bundles[1]["is_fallback"] is False
    assert bundles[0]["key_id"] != bundles[1]["key_id"]
    assert bundles[0]["public_key"] != bundles[1]["public_key"]
    # Once exhausted, the fallback key is reused rather than returning nothing.
    assert bundles[2]["is_fallback"] is True
    assert bundles[3]["is_fallback"] is True
    assert bundles[2]["key_id"] == bundles[3]["key_id"]

    # Every public prekey signature verifies with the owner's signing key.
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    pk = Ed25519PublicKey.from_public_bytes(b64d(dev.signing_b64))
    for bundle in bundles:
        kind = "fallback" if bundle["is_fallback"] else "otk"
        payload = e2ee.key_signing_payload(owner["id"], dev.device_id, kind,
                                           bundle["key_id"], bundle["public_key"])
        pk.verify(b64d(bundle["signature"]), payload.encode())


def test_encrypted_message_validation_storage_and_no_plaintext_leak(client):
    alice = register_user(client, "alice")
    bob = register_user(client, "bob")
    adev = FakeDevice(name="Alice")
    bdev = FakeDevice(name="Bob")
    add_device(client, alice, adev)
    add_device(client, bob, bdev)
    dm_id = make_dm(client, alice, bob)
    recipients = [(alice["id"], adev.device_id), (bob["id"], bdev.device_id)]

    canary = "TOP-SECRET-PLAINTEXT-CANARY-" + uuid.uuid4().hex
    payload = valid_message_payload(alice, adev, dm_id, recipients)
    sent = send_encrypted(client, alice, dm_id, payload)
    assert sent["protocol_version"] == 1
    assert sent["content"] == ""
    assert sent["sender_device_id"] == adev.device_id
    assert sent["e2ee"]["protocol"] == "olm_v1"
    assert sent["e2ee"]["message_id"] == payload["message_id"]
    recipient_devices = {
        (e["recipient_user_id"], e["recipient_device_id"])
        for e in sent["e2ee"]["envelopes"]
    }
    assert recipient_devices == set(recipients)

    # Both participants receive ciphertext-only metadata over REST.
    res = client.get(f"{API}/dms/{dm_id}/messages", headers=bob["headers"])
    assert res.status_code == 200
    msgs = res.json()["messages"]
    assert len(msgs) == 1
    assert msgs[0]["content"] == ""
    assert msgs[0]["protocol_version"] == 1
    assert msgs[0]["e2ee"]["envelopes"]

    # Database and raw SQLite dump contain no plaintext canary; Message.content
    # is empty and ciphertext bodies are exactly the opaque values submitted.
    with SessionLocal() as db:
        row = db.query(models.Message).filter(models.Message.id == payload["message_id"]).one()
        assert row.content == ""
        assert row.protocol_version == 1
        envs = db.query(models.E2EEMessageEnvelope).filter(
            models.E2EEMessageEnvelope.message_id == row.id).all()
        assert len(envs) == len(recipients)
        assert {e.ciphertext for e in envs} == {e["body"] for e in payload["envelopes"]}
        assert all(e.sender_user_id == alice["id"] for e in envs)
    raw = "\n".join(sqlite3.connect(TEST_DB_PATH).iterdump())
    assert canary not in raw

    # Plaintext content, attachments, legacy protocol and wrong protocol are rejected.
    before_count = client.get(f"{API}/dms/{dm_id}/messages", headers=alice["headers"]).json()["messages"]
    for patch, expected in [
        ({"content": canary}, 400),
        ({"protocol": ""}, 400),
        ({"protocol": "legacy_v0"}, 400),
        ({"attachments": [{"url": "/uploads/x"}]}, 400),
        ({"attachment": {"url": "/uploads/x"}}, 400),
    ]:
        bad = valid_message_payload(alice, adev, dm_id, recipients)
        bad.update(patch)
        res = client.post(f"{API}/dms/{dm_id}/messages", headers=alice["headers"], json=bad)
        assert res.status_code == expected, (patch, res.status_code, res.text)
    after_count = client.get(f"{API}/dms/{dm_id}/messages", headers=alice["headers"]).json()["messages"]
    assert len(after_count) == len(before_count) == 1
    assert canary not in "\n".join(sqlite3.connect(TEST_DB_PATH).iterdump())

    # Non-participant cannot send or read the DM.
    cara = register_user(client, "cara")
    cdev = FakeDevice(name="Cara")
    add_device(client, cara, cdev)
    res = client.get(f"{API}/dms/{dm_id}/messages", headers=cara["headers"])
    assert res.status_code == 403
    rogue = valid_message_payload(alice, adev, dm_id, recipients)
    res = client.post(f"{API}/dms/{dm_id}/messages", headers=cara["headers"], json=rogue)
    assert res.status_code == 403


def test_tampering_replay_missing_envelope_recipient_and_revoked_device(client):
    alice = register_user(client, "tamper")
    bob = register_user(client, "bob")
    adev = FakeDevice(name="Alice")
    bdev = FakeDevice(name="Bob")
    add_device(client, alice, adev)
    add_device(client, bob, bdev)
    dm_id = make_dm(client, alice, bob)
    recipients = [(alice["id"], adev.device_id), (bob["id"], bdev.device_id)]

    base = valid_message_payload(alice, adev, dm_id, recipients)
    send_encrypted(client, alice, dm_id, base)
    # Replay of the same message id is rejected even with a new ciphertext.
    replay = valid_message_payload(alice, adev, dm_id, recipients,
                                   message_id=base["message_id"])
    send_encrypted(client, alice, dm_id, replay, expect=409)

    # Ciphertext tampering invalidates the sender's Ed25519 envelope signature.
    tampered = valid_message_payload(alice, adev, dm_id, recipients)
    tampered["envelopes"][1]["body"] = fresh_body()
    send_encrypted(client, alice, dm_id, tampered, expect=400)

    # Envelope signature bound to another message id cannot be transplanted.
    other = valid_message_payload(alice, adev, dm_id, recipients)
    transplanted = valid_message_payload(alice, adev, dm_id, recipients,
                                         message_id=other["message_id"])
    transplanted["envelopes"][0]["signature"] = other["envelopes"][0]["signature"]
    send_encrypted(client, alice, dm_id, transplanted, expect=400)

    # Missing an active recipient device, extra unknown recipient, or wrong
    # participant must fail without storing anything.
    missing = valid_message_payload(alice, adev, dm_id, recipients[:1])
    send_encrypted(client, alice, dm_id, missing, expect=409)
    extra = valid_message_payload(alice, adev, dm_id, recipients + [("x" * 12, "dev-unknown123")])
    send_encrypted(client, alice, dm_id, extra, expect=403)

    # Unknown / revoked sender device is rejected.
    payload = valid_message_payload(alice, adev, dm_id, recipients)
    payload["sender_device_id"] = "dev-notregistered"
    send_encrypted(client, alice, dm_id, payload, expect=403)

    # Bob adds a second device after Alice prepared a bundle: message is stale.
    bdev2 = FakeDevice(name="Bob phone")
    add_device(client, bob, bdev2)
    stale = valid_message_payload(alice, adev, dm_id, recipients)
    send_encrypted(client, alice, dm_id, stale, expect=409)

    # A revoked sender device can no longer send.
    res = client.delete(f"{API}/e2ee/devices/{adev.device_id}", headers=alice["headers"])
    assert res.status_code == 200
    # Revoking the device also terminates the session that registered it.
    assert client.get(f"{API}/users/me", headers=alice["headers"]).status_code == 401
    relogin(client, alice)
    after_revoke = valid_message_payload(alice, adev, dm_id,
                                         [(alice["id"], adev.device_id), (bob["id"], bdev.device_id),
                                          (bob["id"], bdev2.device_id)])
    send_encrypted(client, alice, dm_id, after_revoke, expect=403)

    # Only the original valid message exists.
    msgs = client.get(f"{API}/dms/{dm_id}/messages", headers=bob["headers"]).json()["messages"]
    assert len(msgs) == 1 and msgs[0]["id"] == base["message_id"]


def test_key_rotation_revocation_directory_and_group_rejection(client):
    alice = register_user(client, "rotate")
    bob = register_user(client, "peer")
    adev = FakeDevice("dev-rotation-0001", "Old browser")
    bdev = FakeDevice("dev-peer-0001", "Peer")
    added = add_device(client, alice, adev, otk_count=2, with_fallback=True)
    assert added["device"]["key_version"] == 1
    add_device(client, bob, bdev)

    # Rotate keys for the same device id: key_version increments, old prekeys
    # and fallback are purged and replaced.
    rotated = FakeDevice(adev.device_id, "Renewed browser")
    res = client.post(f"{API}/e2ee/devices", headers=alice["headers"],
                      json=rotated.device_payload(alice["id"], otk_count=1, with_fallback=True))
    assert res.status_code == 200, res.text
    assert res.json()["device"]["key_version"] == 2
    assert res.json()["device"]["keys_changed"] is True

    bundle = client.get(f"{API}/e2ee/users/{alice['id']}/bundle", headers=bob["headers"]).json()
    assert len(bundle["devices"]) == 1
    dev = bundle["devices"][0]
    assert dev["key_version"] == 2
    assert dev["identity_key"] == rotated.identity_b64
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    pk = Ed25519PublicKey.from_public_bytes(b64d(rotated.signing_b64))
    kind = "fallback" if dev["one_time_key"]["is_fallback"] else "otk"
    pk.verify(b64d(dev["one_time_key"]["signature"]),
              e2ee.key_signing_payload(alice["id"], rotated.device_id, kind,
                                       dev["one_time_key"]["key_id"],
                                       dev["one_time_key"]["public_key"]).encode())
    pk.verify(b64d(dev["device_signature"]),
              e2ee.device_signing_payload(alice["id"], rotated.device_id,
                                          rotated.identity_b64, rotated.signing_b64).encode())

    # Add and revoke a second device: it disappears from directory and bundles.
    adev2 = FakeDevice("dev-rotation-0002", "Second browser")
    add_device(client, alice, adev2, otk_count=1, with_fallback=False)
    assert len(client.get(f"{API}/e2ee/users/{alice['id']}/devices",
                          headers=bob["headers"]).json()["devices"]) == 2
    res = client.delete(f"{API}/e2ee/devices/{adev2.device_id}", headers=alice["headers"])
    assert res.status_code == 200
    relogin(client, alice)
    assert len(client.get(f"{API}/e2ee/users/{alice['id']}/devices",
                          headers=bob["headers"]).json()["devices"]) == 1

    # Group DMs are refused explicitly (no insecure shared-key fallback).
    dm = client.post(f"{API}/dms", headers=alice["headers"], json={"user_id": bob["id"]}).json()
    with SessionLocal() as db:
        row = db.query(models.DM).filter(models.DM.id == dm["id"]).one()
        row.is_group = True
        db.commit()
    payload = valid_message_payload(alice, rotated, dm["id"],
                                    [(alice["id"], rotated.device_id),
                                     (bob["id"], bdev.device_id)])
    res = client.post(f"{API}/dms/{dm['id']}/messages", headers=alice["headers"], json=payload)
    assert res.status_code == 400
    assert "group" in res.json()["detail"].lower()

    # Device cap is enforced (test env cap = 3; one active device already exists).
    for i in range(2):
        add_device(client, alice, FakeDevice(f"dev-cap-{i:06d}"), otk_count=0, with_fallback=False)
    overflow = FakeDevice("dev-cap-overflow")
    res = client.post(f"{API}/e2ee/devices", headers=alice["headers"],
                      json=overflow.device_payload(alice["id"], 0, False))
    assert res.status_code == 409


def test_argon2id_legacy_rehash_and_session_invalidation(client):
    user = register_user(client, "hash")
    with SessionLocal() as db:
        row = db.query(models.User).filter(models.User.id == user["id"]).one()
        assert row.password_hash.startswith("$argon2id$")
        assert security.verify_password(user["password"], row.password_hash)
    assert not security.hash_password("x").startswith("pbkdf2")

    # Simulate a legacy PBKDF2 account; login must upgrade it to Argon2id.
    legacy = register_user(client, "legacy")
    legacy_pw = "Legacy-Pass-123!"
    legacy_hash = security.pwd_context.hash(legacy_pw, scheme="pbkdf2_sha256")
    assert legacy_hash.startswith("$pbkdf2-sha256$")
    with SessionLocal() as db:
        row = db.query(models.User).filter(models.User.id == legacy["id"]).one()
        row.password_hash = legacy_hash
        db.commit()
    res = client.post(f"{API}/auth/login", json={"username": legacy["username"], "password": legacy_pw})
    assert res.status_code == 200, res.text
    token = res.json()["access_token"]
    with SessionLocal() as db:
        row = db.query(models.User).filter(models.User.id == legacy["id"]).one()
        assert row.password_hash.startswith("$argon2id$")
        assert security.verify_password(legacy_pw, row.password_hash)

    # Password change invalidates existing access/refresh tokens.
    res = client.post(f"{API}/users/me/password", headers={"Authorization": "Bearer " + token},
                      json={"old_password": legacy_pw, "new_password": "Brand-New-Pass-456!"})
    assert res.status_code == 200, res.text
    assert client.get(f"{API}/users/me", headers={"Authorization": "Bearer " + token}).status_code == 401
    res = client.post(f"{API}/auth/refresh", json={"refresh_token": legacy["refresh"]})
    assert res.status_code == 401


def test_websocket_requires_auth_and_rejects_plaintext_dm(client):
    # Unauthorized / invalid-token WebSocket is closed.
    try:
        with client.websocket_connect("/ws?token=not-a-real-token") as ws:
            ws.receive_json()
        raise AssertionError("invalid token WebSocket should have been closed")
    except WebSocketDisconnect as exc:
        assert exc.code == 4401

    alice = register_user(client, "wsalice")
    bob = register_user(client, "wsbob")
    adev = FakeDevice("dev-wsalice-01")
    bdev = FakeDevice("dev-wsbob-001")
    add_device(client, alice, adev)
    add_device(client, bob, bdev)
    dm_id = make_dm(client, alice, bob)
    canary = "WS-PLAINTEXT-MUST-NOT-STORE-" + uuid.uuid4().hex

    with ws_connect(client, alice) as ws:
        # Drain initial presence/readiness frames then send an illegal legacy DM.
        rid = "req-plaintext-1"
        ws.send_text(json.dumps({
            "type": 604, "request_id": rid,
            "payload": {"dm_id": dm_id, "content": canary, "protocol": "legacy_v0"},
        }))
        got_error = None
        for _ in range(30):
            frame = ws.receive_json()
            if frame.get("request_id") == rid and frame.get("type") == 999:
                got_error = frame["payload"]
                break
        assert got_error is not None, "server did not reject plaintext DM"
        assert got_error.get("code") in {"E2EE_REQUIRED", "E2EE_INVALID"}

    raw = "\n".join(sqlite3.connect(TEST_DB_PATH).iterdump())
    assert canary not in raw
    assert client.get(f"{API}/dms/{dm_id}/messages", headers=alice["headers"]).json()["messages"] == []
