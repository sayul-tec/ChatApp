"""Regression tests for ChatApp security remediation findings.

SAFETY: every test uses a temporary SQLite database, temporary upload/backup
directories, and throwaway accounts. The live chat.db, uploads and backups are
never opened or modified. No live secrets or credentials are read or printed.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import io
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import uuid
from datetime import timedelta
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

BASE = Path(__file__).resolve().parent.parent
ROOT = BASE.parent
sys.path.insert(0, str(BASE))
sys.path.insert(0, str(ROOT))

TEST_DIR = Path(tempfile.mkdtemp(prefix="chatapp-security-regressions-"))
os.environ.setdefault("CHATAPP_DATABASE_URL", f"sqlite:///{(TEST_DIR / 'robust.db').as_posix()}")
os.environ.setdefault("CHATAPP_SHOW_2FA_CODES", "1")
os.environ.setdefault("CHATAPP_SECRET", "regression-test-secret-never-use-in-production")
os.environ.setdefault("CHATAPP_E2EE_MAX_DEVICES", "10")

from cryptography.hazmat.primitives import serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey  # noqa: E402
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from PIL import Image, PngImagePlugin  # noqa: E402

from app import config, e2ee, html_safety, models, permissions, security, twofa_email  # noqa: E402
from app.database import SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402

import backup_chatapp  # noqa: E402

API = "/api/v1"
_orig_upload_dir = config.UPLOAD_DIR


def b64(raw: bytes) -> str:
    return base64.b64encode(raw).decode("ascii")


def png_bytes() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (3, 3), (20, 120, 220)).save(buf, format="PNG")
    return buf.getvalue()


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture()
def temp_uploads(tmp_path, monkeypatch):
    target = tmp_path / "uploads"
    target.mkdir()
    import app.main as main_mod
    import app.routers.channels as channels_mod
    import app.routers.servers as servers_mod
    import app.routers.uploads as uploads_mod
    import app.routers.users as users_mod
    for mod in (main_mod, channels_mod, servers_mod, uploads_mod, users_mod):
        monkeypatch.setattr(mod, "UPLOAD_DIR", target)
    return target


def register(client: TestClient, prefix: str = "u", username: str | None = None) -> dict:
    name = username or f"{prefix}_{uuid.uuid4().hex[:10]}"
    password = "Regression-Pass-123!"
    res = client.post(f"{API}/auth/register", json={
        "username": name, "email": f"{name}@example.com", "password": password,
    })
    assert res.status_code == 200, res.text
    data = res.json()
    return {
        "id": data["user"]["id"], "username": name, "password": password,
        "token": data["access_token"], "refresh": data["refresh_token"],
        "headers": {"Authorization": "Bearer " + data["access_token"]},
    }


def login_user(client: TestClient, user: dict) -> dict:
    res = client.post(f"{API}/auth/login", json={
        "username": user["username"], "password": user["password"],
    })
    assert res.status_code == 200, res.text
    data = res.json()
    if data.get("requires_2fa"):
        raise AssertionError("unexpected 2FA challenge")
    user["token"] = data["access_token"]
    user["refresh"] = data["refresh_token"]
    user["headers"] = {"Authorization": "Bearer " + data["access_token"]}
    return user


class FakeDevice:
    def __init__(self, device_id: str | None = None, name: str = "Test device"):
        self.device_id = device_id or ("dev-" + uuid.uuid4().hex[:16])
        self.signing = Ed25519PrivateKey.generate()
        self.signing_b64 = b64(self.signing.public_key().public_bytes(
            serialization.Encoding.Raw, serialization.PublicFormat.Raw))
        self.identity_b64 = b64(X25519PrivateKey.generate().public_key().public_bytes(
            serialization.Encoding.Raw, serialization.PublicFormat.Raw))
        self.name = name
        self._n = 0

    def sign(self, payload: str) -> str:
        return b64(self.signing.sign(payload.encode("utf-8")))

    def payload(self, user_id: str, otk_count: int = 2, fallback: bool = True) -> dict:
        data = {
            "device_id": self.device_id,
            "identity_key": self.identity_b64,
            "signing_key": self.signing_b64,
            "device_signature": self.sign(e2ee.device_signing_payload(
                user_id, self.device_id, self.identity_b64, self.signing_b64)),
            "device_name": self.name,
            "one_time_keys": [],
        }
        for _ in range(otk_count):
            self._n += 1
            kid = f"otk_{self._n:04d}"
            pub = b64(X25519PrivateKey.generate().public_key().public_bytes(
                serialization.Encoding.Raw, serialization.PublicFormat.Raw))
            data["one_time_keys"].append({
                "key_id": kid, "public_key": pub,
                "signature": self.sign(e2ee.key_signing_payload(
                    user_id, self.device_id, "otk", kid, pub)),
            })
        if fallback:
            kid = f"fallback_{self._n:04d}"
            pub = b64(X25519PrivateKey.generate().public_key().public_bytes(
                serialization.Encoding.Raw, serialization.PublicFormat.Raw))
            data["fallback_key"] = {
                "key_id": kid, "public_key": pub,
                "signature": self.sign(e2ee.key_signing_payload(
                    user_id, self.device_id, "fallback", kid, pub)),
            }
        return data


def add_device(client: TestClient, user: dict, device: FakeDevice,
               otk_count: int = 2, fallback: bool = True) -> dict:
    res = client.post(f"{API}/e2ee/devices", headers=user["headers"],
                      json=device.payload(user["id"], otk_count, fallback))
    assert res.status_code == 200, res.text
    return res.json()


def verify_directory_signature(directory: dict, expected_user_id: str) -> None:
    payload = e2ee.directory_signing_payload(
        expected_user_id, directory["revision"],
        directory.get("directory_devices", directory["devices"]),
        directory["revoked_device_ids"],
    )
    pk = Ed25519PublicKey.from_public_bytes(
        base64.b64decode(directory["directory_key"]))
    pk.verify(base64.b64decode(directory["directory_signature"]), payload.encode("utf-8"))


# ---------------------------------------------------------------------------
# C-01, C-02
# ---------------------------------------------------------------------------

def test_c01_chatapp_secret_fails_closed_for_missing_weak_and_known_defaults():
    env = {k: v for k, v in os.environ.items() if k != "CHATAPP_SECRET"}
    code = "import app.config"
    cases = [
        (env, False),
        ({**env, "CHATAPP_SECRET": ""}, False),
        ({**env, "CHATAPP_SECRET": "short-secret"}, False),
        ({**env, "CHATAPP_SECRET": "net_fix_chat_secret_change_me_2026"}, False),
        ({**env, "CHATAPP_SECRET": "development"}, False),
        ({**env, "CHATAPP_SECRET": "x" * 32}, True),
    ]
    for case_env, should_work in cases:
        proc = subprocess.run([sys.executable, "-c", code], cwd=str(BASE), env=case_env,
                              capture_output=True, text=True, timeout=60)
        if should_work:
            assert proc.returncode == 0, proc.stderr
        else:
            assert proc.returncode != 0, "insecure CHATAPP_SECRET was accepted"
            assert "CHATAPP_SECRET" in (proc.stderr + proc.stdout)


def test_c02_no_builtin_superadmin_or_fixed_dev_account_bypass(client):
    # No built-in global admin or dev identity constants remain.
    assert config.SUPERADMIN_USERNAMES == set()
    assert not hasattr(config, "DEV_TESTING_USERNAME")
    assert not hasattr(config, "DEFAULT_SUPERADMINS")
    assert permissions.is_developer(SimpleNamespace(username="dev_testing")) is False
    assert twofa_email.is_dev_testing(SimpleNamespace(username="dev_testing")) is False
    assert twofa_email.is_dev_testing_code(SimpleNamespace(username="dev_testing"), "123456") is False

    # Even an account literally named dev_testing gets no admin/dev bypass.
    user = register(client, "dev", username="dev_testing")
    assert client.get(f"{API}/admin/stats", headers=user["headers"]).status_code == 403
    assert client.get(f"{API}/dev/status", headers=user["headers"]).status_code == 403
    assert client.get(f"{API}/users/me", headers=user["headers"]).status_code == 200
    me = client.get(f"{API}/users/me", headers=user["headers"]).json()
    assert me["is_developer"] is False
    assert not me.get("is_superadmin")

    # The retired provisioning helper refuses to run.
    proc = subprocess.run([sys.executable, str(BASE / "create_dev_testing.py")],
                          cwd=str(BASE), capture_output=True, text=True, timeout=30)
    assert proc.returncode != 0
    assert "retired" in (proc.stderr + proc.stdout).lower()


# ---------------------------------------------------------------------------
# C-03, M-05 (uploads/attachment safety and xss content)
# ---------------------------------------------------------------------------

def test_c03_uploads_reject_active_content_and_serve_attachments_safely(client, temp_uploads):
    user = register(client, "upload")
    h = user["headers"]
    png = png_bytes()

    bad = [
        ("evil.html", b"<html><script>alert(1)</script></html>", "text/html"),
        ("evil.svg", b"<svg xmlns='http://www.w3.org/2000/svg' onload='alert(1)'></svg>", "image/svg+xml"),
        ("evil.xml", b"<?xml version='1.0'?><root/>", "application/xml"),
        ("evil.js", b"alert(1)", "application/javascript"),
        ("evil.exe", b"MZ\x90\x00", "application/octet-stream"),
        ("disguised.png", b"<html><script>alert(1)</script></html>", "image/png"),
        ("notes.txt", b"<svg onload=alert(1)>", "text/plain"),
        ("x.svg.png", png, "image/png"),  # dangerous component in supplied filename
    ]
    for filename, data, ctype in bad:
        res = client.post(f"{API}/uploads/attachment", headers=h,
                          files={"file": (filename, data, ctype)})
        assert res.status_code in (400, 415), (filename, res.status_code, res.text)

    # Valid raster image gets a random canonical extension and inline safe headers.
    res = client.post(f"{API}/uploads/attachment", headers=h,
                      files={"file": ("photo.PNG", png, "application/octet-stream")})
    assert res.status_code == 200, res.text
    info = res.json()
    assert info["url"].startswith("/uploads/") and info["url"].endswith(".png")
    assert "photo" not in info["url"] and info["content_type"] == "image/png"
    served = client.get(info["url"])
    assert served.status_code == 200
    assert served.headers["content-type"].startswith("image/png")
    assert served.headers["content-disposition"].startswith("inline")
    assert "sandbox" in served.headers["content-security-policy"]
    assert served.headers["x-content-type-options"] == "nosniff"
    assert served.headers["cross-origin-resource-policy"] == "same-origin"

    # Passive document is stored as attachment-only with a sandbox CSP.
    res = client.post(f"{API}/uploads/attachment", headers=h,
                      files={"file": ("doc.txt", b"hello world", "text/plain")})
    assert res.status_code == 200, res.text
    url = res.json()["url"]
    assert url.endswith(".txt")
    served = client.get(url)
    assert served.headers["content-disposition"].startswith("attachment")
    assert served.headers["content-type"].startswith("application/octet-stream")
    assert served.headers["x-content-type-options"] == "nosniff"
    assert "sandbox" in served.headers["content-security-policy"]

    # Unknown non-active extension gets neutral .bin + attachment.
    res = client.post(f"{API}/uploads/attachment", headers=h,
                      files={"file": ("blob.unknown", b"plain data", "application/octet-stream")})
    assert res.status_code == 200, res.text
    assert res.json()["url"].endswith(".bin")
    assert client.get(res.json()["url"]).headers["content-disposition"].startswith("attachment")

    # Historically stored active files are still never served inline.
    legacy = temp_uploads / "legacy_upload.html"
    legacy.write_text("<html><script>alert(1)</script></html>", encoding="utf-8")
    served = client.get("/uploads/legacy_upload.html")
    assert served.status_code == 200
    assert served.headers["content-disposition"].startswith("attachment")
    assert served.headers["content-type"].startswith("application/octet-stream")
    assert served.headers["x-content-type-options"] == "nosniff"
    assert "sandbox" in served.headers["content-security-policy"]
    assert client.get("/uploads/../robust.db").status_code == 404


def test_c03_valid_png_with_markup_like_metadata_is_accepted(client, temp_uploads):
    """Real PNG bytes may contain HTML-like substrings and must still upload."""
    info = PngImagePlugin.PngInfo()
    info.add_text("Comment", "<script>alert(1)</script> <svg onload=alert(1)>")
    buf = io.BytesIO()
    Image.new("RGB", (16, 16), (20, 120, 220)).save(buf, format="PNG", pnginfo=info)
    png = buf.getvalue()
    assert b"<script" in png[:131072]

    user = register(client, "pngmeta")
    headers = user["headers"]
    avatar = client.post(
        f"{API}/users/me/avatar",
        headers=headers,
        files={"avatar": ("profile.png", png, "image/png")},
    )
    assert avatar.status_code == 200, avatar.text
    assert avatar.json()["avatar_url"].endswith(".png")
    served = client.get(avatar.json()["avatar_url"])
    assert served.status_code == 200
    assert served.headers["content-type"].startswith("image/png")
    assert served.headers["x-content-type-options"] == "nosniff"
    assert "sandbox" in served.headers["content-security-policy"]

    attachment = client.post(
        f"{API}/uploads/attachment",
        headers=headers,
        files={"file": ("profile.png", png, "image/png")},
    )
    assert attachment.status_code == 200, attachment.text
    assert attachment.json()["url"].endswith(".png")
    assert attachment.json()["content_type"] == "image/png"


def test_c03_channel_file_avatar_and_server_icon_use_same_validation(client, temp_uploads):
    user = register(client, "up2")
    h = user["headers"]
    png = png_bytes()
    server = client.post(f"{API}/servers", headers=h, json={"name": "Upload Test"}).json()
    channels = client.get(f"{API}/servers/{server['id']}/channels", headers=h).json()
    channel_items = channels.get("channels") or channels if isinstance(channels, list) else channels.get("channels")
    if isinstance(channels, dict) and "channels" in channels:
        channel_items = channels["channels"]
    assert channel_items
    channel_id = channel_items[0]["id"]

    # Channel attachment endpoint must reject HTML/SVG/script content.
    for name, data, ctype in [
        ("evil.html", b"<script>alert(1)</script>", "text/html"),
        ("evil.svg", b"<svg onload=alert(1)>", "image/svg+xml"),
    ]:
        res = client.post(f"{API}/channels/{channel_id}/files", headers=h,
                          files={"file": (name, data, ctype)})
        assert res.status_code in (400, 415), (name, res.status_code, res.text)
    res = client.post(f"{API}/channels/{channel_id}/files", headers=h,
                      files={"file": ("pic.png", png, "image/png")})
    assert res.status_code == 200, res.text
    assert res.json()["url"].endswith(".png") and "pic.png" not in res.json()["url"]

    # Avatar endpoint requires a verified raster image.
    res = client.post(f"{API}/users/me/avatar", headers=h,
                      files={"avatar": ("a.svg", b"<svg onload=alert(1)>", "image/svg+xml")})
    assert res.status_code in (400, 415), res.text
    res = client.post(f"{API}/users/me/avatar", headers=h,
                      files={"avatar": ("a.html", b"<html></html>", "text/html")})
    assert res.status_code in (400, 415), res.text
    res = client.post(f"{API}/users/me/avatar", headers=h,
                      files={"avatar": ("a.png", png, "image/png")})
    assert res.status_code == 200, res.text
    assert res.json()["avatar_url"].endswith(".png")

    # Server icons use the same image-only validation and random names.
    res = client.post(f"{API}/servers/{server['id']}/icon", headers=h,
                      files={"icon": ("icon.svg", b"<svg onload=alert(1)>", "image/svg+xml")})
    assert res.status_code in (400, 415), res.text
    res = client.post(f"{API}/servers/{server['id']}/icon", headers=h,
                      files={"icon": ("icon.html", b"<script>alert(1)</script>", "text/html")})
    assert res.status_code in (400, 415), res.text
    res = client.post(f"{API}/servers/{server['id']}/icon", headers=h,
                      files={"icon": ("icon.png", png, "image/png")})
    assert res.status_code == 200, res.text
    assert res.json()["icon_url"].endswith(".png") and "icon.png" not in res.json()["icon_url"]


def test_c03_payload_attachments_reject_remote_and_traversal_urls():
    from app import attachments
    clean = attachments.collect_attachments({"attachments": [
        {"url": "/uploads/abc123.png", "filename": "a.png", "content_type": "image/png"},
        {"url": "https://evil.example/x.png", "filename": "x.png"},
        {"url": "javascript:alert(1)", "filename": "x"},
        {"url": "/uploads/../server.py", "filename": "x"},
        {"url": "//evil.example/uploads/a.png", "filename": "x"},
        {"url": "/uploads/evil.html", "filename": "x.html", "content_type": "text/html"},
    ]})
    assert len(clean) == 2
    assert clean[0]["url"] == "/uploads/abc123.png" and clean[0]["content_type"] == "image/png"
    assert clean[1]["url"] == "/uploads/evil.html"
    assert clean[1]["content_type"] == "application/octet-stream"


# ---------------------------------------------------------------------------
# H-01: server-side HTML/CSS allowlist sanitizers
# ---------------------------------------------------------------------------

def test_h01_server_html_and_css_sanitizers_block_xss_vectors():
    vectors = [
        "<script>alert(1)</script>",
        "<img src=x onerror=alert(1)>",
        "<svg onload=alert(1)><circle/></svg>",
        "<iframe srcdoc='<script>alert(1)</script>'></iframe>",
        "<a href='javascript:alert(1)'>x</a>",
        "<a href='java&#x09;script:alert(1)'>x</a>",
        "<a href='data:text/html,<script>alert(1)</script>'>x</a>",
        "<div style='background:url(javascript:alert(1))' onclick='alert(1)'>x</div>",
        "<scr<script>ipt>alert(1)</scr</script>ipt>",
        "&lt;script&gt;alert(1)&lt;/script&gt;",
        "<math><mtext><script>alert(1)</script></mtext></math>",
    ]
    for raw in vectors:
        out = html_safety.sanitize_html(raw)
        low = out.lower()
        assert "<script" not in low and "<svg" not in low and "<iframe" not in low
        assert "<math" not in low and "onerror=" not in low and "onload=" not in low
        assert "onclick=" not in low and "javascript:" not in low and "data:text/html" not in low
        assert "srcdoc" not in low and "style=" not in low
        import re as _re
        emitted = {tag.lower() for tag in _re.findall(r"<\s*/?\s*([a-zA-Z0-9]+)", out)}
        assert emitted <= html_safety.ALLOWED_TAGS, (raw, emitted)

    safe = html_safety.sanitize_html(
        '<div class="ok" data-x="1"><a href="https://example.com" target="_blank" rel="opener">Hi</a>'
        '<button disabled>Go</button></div>')
    assert '<div class="ok" data-x="1">' in safe
    assert 'href="https://example.com"' in safe and 'target="_blank"' in safe
    assert 'rel="noopener noreferrer"' in safe
    assert "<button disabled" in safe

    css_vectors = [
        "background:url(javascript:alert(1))",
        "background:\\75 rl(javascript:alert(1))",
        "background:u\\72 l(https://evil.example/x.png)",
        "@import url('https://evil.example/x.css');",
        "width:expression(alert(1))",
        "-moz-binding:url(x)",
        "behavior:url(x.htc)",
        "background:image-set(url(x) 1x)",
        "color:red;</style><script>alert(1)</script>",
        "background:url(data:image/svg+xml,<svg onload=alert(1)>)",
    ]
    for raw in css_vectors:
        out = html_safety.sanitize_css(raw).lower()
        assert "javascript" not in out and "vbscript" not in out and "expression" not in out
        assert "url(" not in out and "<" not in out and "@import" not in out
        assert "behavior:" not in out and "-moz-binding" not in out
        assert "image-set(" not in out and "data:" not in out
    assert "color: red" in html_safety.sanitize_css("color: red")


def test_h01_cutscene_and_story_delivery_sanitizes_legacy_rows_on_read():
    from app import cutscenes, stories
    evil_html = '<div onclick="alert(1)"><script>alert(2)</script><img src=x onerror="alert(3)"></div>'
    evil_css = "@import url(https://evil.example/a.css); background:url(javascript:alert(1)); color: red"
    scene = SimpleNamespace(
        id="scene-x", title="T", message="M", html=evil_html, css=evil_css,
        template_name="Custom", duration_seconds=0, dismissible=True, created_by="",
        sent_at=None, audience="all", target_user_ids="[]", status="active",
        expires_at=None, created_at=None,
    )
    payload = cutscenes.scene_to_payload(scene)
    assert "<script" not in payload["html"] and "onerror=" not in payload["html"]
    assert "onclick=" not in payload["html"] and "javascript:" not in payload["css"]
    assert "@import" not in payload["css"] and "color: red" in payload["css"]
    template = SimpleNamespace(id="t", name="N", description="", html=evil_html, css=evil_css,
                              builtin=False, created_at=None, updated_at=None)
    tpayload = cutscenes.template_to_dict(template)
    assert "<script" not in tpayload["html"] and "javascript:" not in tpayload["css"]
    step = SimpleNamespace(id="s", name="S", title="T", message="M", html=evil_html,
                           css=evil_css, template_name="Custom", choices="[]")
    spayload = stories.step_to_payload(step)
    assert "<script" not in spayload["html"] and "onerror=" not in spayload["html"]
    assert "javascript:" not in spayload["css"] and "@import" not in spayload["css"]


# ---------------------------------------------------------------------------
# H-02, H-03, H-06, M-01: signed directory, key changes, terminal revocation, OTK claims
# ---------------------------------------------------------------------------

def test_h02_signed_revisioned_directory_and_tamper_detection(client):
    alice = register(client, "dir_a")
    bob = register(client, "dir_b")
    adev = FakeDevice(name="Alice")
    add_device(client, alice, adev, otk_count=2)

    d1 = client.get(f"{API}/e2ee/users/{alice['id']}/devices", headers=bob["headers"]).json()
    verify_directory_signature(d1, alice["id"])
    assert d1["revision"] >= 1 and len(d1["devices"]) == 1
    assert "one_time_key" not in d1["devices"][0]
    assert d1["directory_key"] and d1["directory_signature"]

    # Tampering with any signed directory field fails verification.
    tampered = dict(d1)
    tampered["devices"] = [dict(d1["devices"][0], device_name="changed")]
    with pytest.raises(Exception):
        verify_directory_signature(tampered, alice["id"])
    tampered2 = dict(d1)
    tampered2["revision"] = d1["revision"] + 1
    with pytest.raises(Exception):
        verify_directory_signature(tampered2, alice["id"])

    # Adding/rotating/revoking bumps the signed revision monotonically.
    add_device(client, alice, FakeDevice(name="Alice 2"), otk_count=1, fallback=False)
    d2 = client.get(f"{API}/e2ee/users/{alice['id']}/devices", headers=bob["headers"]).json()
    verify_directory_signature(d2, alice["id"])
    assert d2["revision"] > d1["revision"] and len(d2["devices"]) == 2

    rotated = FakeDevice(adev.device_id, "Alice rotated")
    res = client.post(f"{API}/e2ee/devices", headers=alice["headers"],
                      json=rotated.payload(alice["id"], 1, False))
    assert res.status_code == 200 and res.json()["device"]["keys_changed"] is True
    d3 = client.get(f"{API}/e2ee/users/{alice['id']}/devices", headers=bob["headers"]).json()
    verify_directory_signature(d3, alice["id"])
    assert d3["revision"] > d2["revision"]
    assert any(dev["device_id"] == adev.device_id and dev["key_version"] == 2
               for dev in d3["devices"])

    # Same directory on /e2ee/devices (self view) is also signed.
    self_dir = client.get(f"{API}/e2ee/devices", headers=alice["headers"]).json()
    verify_directory_signature(self_dir, alice["id"])
    assert self_dir["revision"] == d3["revision"]


def test_h06_revocation_is_terminal_wipes_keys_and_invalidates_sessions(client):
    alice = register(client, "rev_a")
    bob = register(client, "rev_b")
    dev = FakeDevice("dev-terminal-0001", name="Alice phone")
    add_device(client, alice, dev, otk_count=2)
    sid = security.decode_token(alice["token"])["sid"]

    # Re-registering the same device id with rotated keys is allowed before revocation.
    rotated = FakeDevice(dev.device_id, "Alice phone rotated")
    res = client.post(f"{API}/e2ee/devices", headers=alice["headers"],
                      json=rotated.payload(alice["id"], 2, False))
    assert res.status_code == 200

    res = client.delete(f"{API}/e2ee/devices/{dev.device_id}", headers=alice["headers"])
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["success"] is True and body["device_id"] == dev.device_id

    # Linked auth session and refresh token are dead immediately.
    assert client.get(f"{API}/users/me", headers=alice["headers"]).status_code == 401
    res = client.post(f"{API}/auth/refresh", json={"refresh_token": alice["refresh"]})
    assert res.status_code == 401
    res = client.post(f"{API}/auth/ws-ticket", headers=alice["headers"])
    assert res.status_code == 401

    login_user(client, alice)
    directory = client.get(f"{API}/e2ee/users/{alice['id']}/devices", headers=bob["headers"]).json()
    verify_directory_signature(directory, alice["id"])
    assert directory["devices"] == []
    assert dev.device_id in directory["revoked_device_ids"]

    # Revocation is permanent: same device id cannot be registered again, even with fresh keys.
    again = FakeDevice(dev.device_id, "Resurrect attempt")
    res = client.post(f"{API}/e2ee/devices", headers=alice["headers"],
                      json=again.payload(alice["id"], 1, True))
    assert res.status_code == 403 and "revoked" in res.text.lower()
    # Directory remains revoked and empty.
    directory2 = client.get(f"{API}/e2ee/users/{alice['id']}/devices", headers=bob["headers"]).json()
    assert directory2["revision"] >= directory["revision"]
    assert directory2["devices"] == [] and dev.device_id in directory2["revoked_device_ids"]

    # Keys and one-time keys for the revoked device are cleared in storage.
    with SessionLocal() as db:
        row = db.query(models.E2EEDevice).filter(
            models.E2EEDevice.user_id == alice["id"],
            models.E2EEDevice.device_id == dev.device_id,
        ).one()
        assert row.revoked_at is not None
        assert row.identity_key == "" and row.signing_key == ""
        assert row.fallback_key == "" and row.device_signature == ""
        assert db.query(models.E2EEOneTimeKey).filter(
            models.E2EEOneTimeKey.device_pk == row.id).count() == 0
    # A revoked device is not returned by bundle claims either.
    bundle = client.get(f"{API}/e2ee/users/{alice['id']}/bundle?device_id={dev.device_id}",
                        headers=bob["headers"])
    assert bundle.status_code == 200 and bundle.json()["devices"] == []


def test_m01_directory_does_not_claim_keys_targeted_claims_consume_only_requested_device(client):
    alice = register(client, "otk_a")
    bob = register(client, "otk_b")
    d1 = FakeDevice("dev-otk-000001")
    d2 = FakeDevice("dev-otk-000002")
    add_device(client, alice, d1, otk_count=2, fallback=True)
    add_device(client, alice, d2, otk_count=2, fallback=True)

    # Repeated directory reads (including signed revisions) never consume prekeys.
    for _ in range(3):
        res = client.get(f"{API}/e2ee/users/{alice['id']}/devices", headers=bob["headers"])
        assert res.status_code == 200
        assert all("one_time_key" not in d for d in res.json()["devices"])
    self_view = client.get(f"{API}/e2ee/devices", headers=alice["headers"]).json()
    assert sum(d["one_time_key_count"] for d in self_view["devices"]) == 4

    # claim=false returns no prekeys and consumes nothing.
    res = client.get(f"{API}/e2ee/users/{alice['id']}/bundle?device_id=dev-bob-000001&claim=false",
                     headers=bob["headers"])
    assert res.status_code == 200
    assert all(d["one_time_key"] is None for d in res.json()["devices"])

    # A targeted claim consumes exactly one OTK from only the requested device.
    res = client.get(
        f"{API}/e2ee/users/{alice['id']}/bundle?device_id=dev-bob-000001&target_device_id={d1.device_id}",
        headers=bob["headers"])
    assert res.status_code == 200, res.text
    data = res.json()
    assert [d["device_id"] for d in data["devices"]] == [d1.device_id]
    otk = data["devices"][0]["one_time_key"]
    assert otk and otk["is_fallback"] is False and otk["key_id"].startswith("otk_")
    # Bundle response still carries the full signed directory for verification.
    verify_directory_signature(data, alice["id"])
    assert len(data["directory_devices"]) == 2
    with SessionLocal() as db:
        counts = {}
        for dev_id in (d1.device_id, d2.device_id):
            row = db.query(models.E2EEDevice).filter(
                models.E2EEDevice.user_id == alice["id"],
                models.E2EEDevice.device_id == dev_id).one()
            counts[dev_id] = db.query(models.E2EEOneTimeKey).filter(
                models.E2EEOneTimeKey.device_pk == row.id,
                models.E2EEOneTimeKey.claimed_at.is_(None)).count()
        assert counts[d1.device_id] == 1 and counts[d2.device_id] == 2

    # Rate limiting rejects a flood of claims before draining the remaining pool.
    import app.e2ee as e2ee_mod
    old_limit = e2ee_mod.CLAIM_RATE_LIMIT
    try:
        e2ee_mod.CLAIM_RATE_LIMIT = 2
        e2ee_mod._claim_events.clear()
        for _ in range(2):
            ok = client.get(
                f"{API}/e2ee/users/{alice['id']}/bundle?device_id=dev-bob-000001&target_device_id={d2.device_id}",
                headers=bob["headers"])
            assert ok.status_code == 200
        limited = client.get(
            f"{API}/e2ee/users/{alice['id']}/bundle?device_id=dev-bob-000001&target_device_id={d2.device_id}",
            headers=bob["headers"])
        assert limited.status_code == 429
        # claim=false remains usable for directory reads under the claim limit.
        allowed = client.get(
            f"{API}/e2ee/users/{alice['id']}/bundle?device_id=dev-bob-000001&target_device_id={d2.device_id}&claim=false",
            headers=bob["headers"])
        assert allowed.status_code == 200
    finally:
        e2ee_mod.CLAIM_RATE_LIMIT = old_limit
        e2ee_mod._claim_events.clear()


# ---------------------------------------------------------------------------
# H-04, H-05: sessions, refresh rotation/reuse, logout, WS tickets
# ---------------------------------------------------------------------------

def test_h04_refresh_rotation_reuse_detection_logout_and_session_isolation(client):
    user = register(client, "sess")
    access1, refresh1 = user["token"], user["refresh"]
    claims = security.decode_token(access1)
    assert claims["sid"] and claims["jti"]
    rclaims = security.decode_token(refresh1)
    assert rclaims["sid"] == claims["sid"] and rclaims["jti"]

    # Normal rotation: new pair works, old access still valid for this session.
    res = client.post(f"{API}/auth/refresh", json={"refresh_token": refresh1})
    assert res.status_code == 200, res.text
    rotated = res.json()
    access2, refresh2 = rotated["access_token"], rotated["refresh_token"]
    assert access2 != access1 and refresh2 != refresh1
    h2 = {"Authorization": "Bearer " + access2}
    assert client.get(f"{API}/users/me", headers=h2).status_code == 200

    # Replaying the already-used refresh token is detected and revokes the session.
    replay = client.post(f"{API}/auth/refresh", json={"refresh_token": refresh1})
    assert replay.status_code == 401
    assert client.get(f"{API}/users/me", headers=h2).status_code == 401
    assert client.post(f"{API}/auth/refresh", json={"refresh_token": refresh2}).status_code == 401

    # Fresh login/session; logout revokes only that session, not other logins.
    user2 = login_user(client, user)
    other = dict(user)
    login_user(client, other)  # independent second login/session
    res = client.post(f"{API}/auth/logout", headers=user2["headers"],
                      json={"refresh_token": user2["refresh"]})
    assert res.status_code == 200, res.text
    assert client.get(f"{API}/users/me", headers=user2["headers"]).status_code == 401
    assert client.post(f"{API}/auth/refresh", json={"refresh_token": user2["refresh"]}).status_code == 401
    assert client.post(f"{API}/auth/ws-ticket", headers=user2["headers"]).status_code == 401
    # The independent session is untouched.
    assert client.get(f"{API}/users/me", headers=other["headers"]).status_code == 200
    # Logout endpoint also accepts access token only (no body).
    res = client.post(f"{API}/auth/logout", headers=other["headers"])
    assert res.status_code == 200, res.text
    assert client.get(f"{API}/users/me", headers=other["headers"]).status_code == 401


def test_h05_websocket_uses_single_use_ticket_never_jwt_url(client):
    from starlette.websockets import WebSocketDisconnect
    user = register(client, "wst")
    # A raw JWT in the URL is not accepted.
    with pytest.raises(WebSocketDisconnect) as exc:
        with client.websocket_connect("/ws?token=" + user["token"]) as ws:
            ws.receive_json()
    assert exc.value.code == 4401

    res = client.post(f"{API}/auth/ws-ticket", headers=user["headers"])
    assert res.status_code == 200, res.text
    ticket = res.json()["ticket"]
    assert ticket and user["token"] not in ticket
    subprotocol = "chatapp.v1." + ticket
    with client.websocket_connect("/ws", subprotocols=[subprotocol]) as ws:
        ws.send_text(json.dumps({"type": 103, "request_id": "hb1", "payload": {}}))
        # Should stay open and acknowledge the heartbeat.
        for _ in range(30):
            frame = ws.receive_json()
            if frame.get("type") == 104 and frame.get("request_id") == "hb1":
                break
        else:
            raise AssertionError("heartbeat was not acknowledged")
    # A ticket in the URL/query string is not accepted at all.
    fresh_query_ticket = client.post(f"{API}/auth/ws-ticket", headers=user["headers"]).json()["ticket"]
    with pytest.raises(WebSocketDisconnect) as exc_query:
        with client.websocket_connect("/ws?ticket=" + fresh_query_ticket) as ws:
            ws.receive_json()
    assert exc_query.value.code == 4401
    # Ticket is single-use: replay is rejected.
    with pytest.raises(WebSocketDisconnect) as exc2:
        with client.websocket_connect("/ws", subprotocols=[subprotocol]) as ws:
            ws.receive_json()
    assert exc2.value.code == 4401

    # Expired tickets are rejected.
    ticket2 = client.post(f"{API}/auth/ws-ticket", headers=user["headers"]).json()["ticket"]
    with SessionLocal() as db:
        from app.security import hash_ws_ticket
        from datetime import timedelta
        row = db.query(models.WebSocketTicket).filter(
            models.WebSocketTicket.ticket_hash == hash_ws_ticket(ticket2)).one()
        row.expires_at = models.utcnow() - timedelta(seconds=5)
        db.commit()
    with pytest.raises(WebSocketDisconnect) as exc3:
        with client.websocket_connect("/ws", subprotocols=["chatapp.v1." + ticket2]) as ws:
            ws.receive_json()
    assert exc3.value.code == 4401

    # Logout invalidates unused tickets and closes live sockets for that session.
    ticket3 = client.post(f"{API}/auth/ws-ticket", headers=user["headers"]).json()["ticket"]
    client.post(f"{API}/auth/logout", headers=user["headers"], json={"refresh_token": user["refresh"]})
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/ws", subprotocols=["chatapp.v1." + ticket3]) as ws:
            ws.receive_json()


def test_m05_ws_internal_errors_do_not_leak_and_dm_typing_requires_participant(client, monkeypatch):
    import app.ws_handlers as wh
    alice = register(client, "ws_a")
    bob = register(client, "ws_b")
    cara = register(client, "ws_c")
    dm = client.post(f"{API}/dms", headers=alice["headers"], json={"user_id": bob["id"]}).json()

    sent = []

    async def fake_send(user_id, message):
        sent.append((user_id, json.loads(message)))

    monkeypatch.setattr(wh.manager, "send_to_user", fake_send)

    # Non-participant DM typing is rejected and produces no relayed typing event.
    asyncio.run(wh.handle_ws_message(SimpleNamespace(id=cara["id"]), json.dumps({
        "type": wh.DM_TYPING_START, "request_id": "typing-cara",
        "payload": {"dm_id": dm["id"]},
    })))
    assert sent, "expected an error response"
    kinds = [frame.get("type") for _, frame in sent]
    assert wh.ERROR in kinds or any(frame.get("request_id") == "typing-cara" and frame.get("type") != wh.CHANNEL_TYPING_START for _, frame in sent)
    assert wh.CHANNEL_TYPING_START not in kinds

    # Unexpected internal exceptions return a generic error, never exception text.
    sent.clear()
    async def boom(*args, **kwargs):
        raise RuntimeError("SECRET-INTERNAL-DETAILS-should-not-leak")

    monkeypatch.setattr(wh, "_dispatch", boom)
    asyncio.run(wh.handle_ws_message(SimpleNamespace(id=alice["id"]), json.dumps({
        "type": wh.DM_TYPING_START, "request_id": "boom-1", "payload": {},
    })))
    assert sent
    raw = json.dumps(sent)
    assert "SECRET-INTERNAL-DETAILS" not in raw
    assert "Internal server error" in raw


# ---------------------------------------------------------------------------
# H-07, M-02, M-03, M-04: frontend pins/CSP/SRI and client logic via Node
# ---------------------------------------------------------------------------

def test_h07_web_csp_sri_and_e2ee_asset_integrity(client, temp_uploads):
    web = BASE / "web"
    index = (web / "index.html").read_text(encoding="utf-8")
    reset = (web / "reset.html").read_text(encoding="utf-8")
    app_js = (web / "app.js").read_text(encoding="utf-8")
    e2ee_js = (web / "e2ee.js").read_text(encoding="utf-8")

    # No inline script blocks or inline event handlers remain in pages.
    import re
    assert not re.search(r"<script(?![^>]*\bsrc=)[^>]*>", index, re.I)
    assert not re.search(r"<script(?![^>]*\bsrc=)[^>]*>", reset, re.I)
    assert not re.search(r"\son[a-z]+\s*=", index, re.I)

    # Every external JS/CSS asset in index/reset has a matching SRI pin.
    def sri(path: Path) -> str:
        return "sha384-" + base64.b64encode(hashlib.sha384(path.read_bytes()).digest()).decode("ascii")

    for page_name, page in (("index.html", index), ("reset.html", reset)):
        tags = re.findall(r"<(?:script|link)\b[^>]*>", page, re.I)
        checked = 0
        for tag in tags:
            m = re.search(r'\b(?:src|href)="([^"]+\.(?:js|css)(?:\?[^"]*)?)"', tag)
            if not m:
                continue
            asset = web / m.group(1).split("?", 1)[0]
            assert asset.is_file(), (page_name, m.group(1))
            im = re.search(r'\bintegrity="([^"]+)"', tag)
            assert im and im.group(1) == sri(asset), (page_name, m.group(1), "SRI mismatch")
            checked += 1
        assert checked >= (6 if page_name == "index.html" else 1)

    # Pins contain real SHA-256 hex digests, never placeholders, and match bytes.
    def pin(text: str, name: str) -> str:
        m = re.search(rf'const {name} = "([0-9a-f]{{64}})";', text)
        assert m, f"missing pin {name}"
        return m.group(1)

    assert pin(e2ee_js, "VENDOR_JS_SHA256") == hashlib.sha256((web / "vendor/vodozemac/kinsh_vodozemac_wasm.js").read_bytes()).hexdigest()
    assert pin(e2ee_js, "VENDOR_WASM_SHA256") == hashlib.sha256((web / "vendor/vodozemac/kinsh_vodozemac_wasm_bg.wasm").read_bytes()).hexdigest()
    assert pin(app_js, "E2EE_JS_SHA256") == hashlib.sha256((web / "e2ee.js").read_bytes()).hexdigest()
    assert "__PIN_" not in app_js and "__PIN_" not in e2ee_js

    # Web pages receive strict CSP: no unsafe-inline scripts, no remote objects.
    res = client.get("/web/")
    assert res.status_code == 200
    csp = res.headers.get("content-security-policy", "")
    assert "default-src 'self'" in csp
    script_src = next(part for part in csp.split(";") if part.strip().startswith("script-src"))
    assert "'unsafe-inline'" not in script_src and "'unsafe-eval'" not in script_src
    assert "'self'" in script_src and "blob:" in script_src and "'wasm-unsafe-eval'" in script_src
    assert "object-src 'none'" in csp and "frame-ancestors 'none'" in csp and "base-uri 'self'" in csp
    for path in ("/", "/privacy", "/terms", "/reset"):
        assert "default-src 'self'" in client.get(path).headers.get("content-security-policy", "")
    assert client.get("/web/index.html").headers.get("x-content-type-options") == "nosniff"

    # Service worker cache version was bumped and includes the external theme init.
    sw = (web / "sw.js").read_text(encoding="utf-8")
    assert "chatapp-shell-v57" in sw and '"./theme-init.js"' in sw


# ---------------------------------------------------------------------------
# H-08: encrypted/authenticated backups
# ---------------------------------------------------------------------------

def _make_backup_source(tmp_path: Path):
    src = tmp_path / "source"
    uploads = src / "uploads"
    uploads.mkdir(parents=True)
    db = src / "chat.db"
    con = sqlite3.connect(db)
    try:
        con.execute("CREATE TABLE secrets (id INTEGER PRIMARY KEY, value TEXT)")
        con.execute("INSERT INTO secrets (value) VALUES (?)", ("BACKUP-PLAINTEXT-CANARY-" + uuid.uuid4().hex,))
        con.commit()
    finally:
        con.close()
    (uploads / "pic.bin").write_bytes(b"UPLOAD-PLAINTEXT-CANARY-" + uuid.uuid4().hex.encode())
    out = tmp_path / "backups"
    out.mkdir()
    legacy = out / "chatapp-backup-20261222-171812.zip"
    legacy.write_bytes(b"LEGACY-UNENCRYPTED-BACKUP-MUST-BE-PRESERVED")
    return db, uploads, out, legacy


def _run_backup(args: list[str], env_key: str | None):
    env = {k: v for k, v in os.environ.items() if k != "CHATAPP_BACKUP_KEY"}
    if env_key is not None:
        env["CHATAPP_BACKUP_KEY"] = env_key
    return subprocess.run([sys.executable, str(ROOT / "backup_chatapp.py"), *args],
                          cwd=str(ROOT), env=env, capture_output=True, text=True, timeout=120)


def test_h08_backup_requires_strong_key_encrypts_and_detects_tampering(tmp_path):
    db, uploads, out, legacy = _make_backup_source(tmp_path)
    strong = "backup-test-passphrase-" + uuid.uuid4().hex
    base_args = ["--db", str(db), "--uploads", str(uploads), "--out", str(out), "--quiet"]

    # Missing or weak keys fail closed and create no archive.
    assert _run_backup(base_args, None).returncode == 2
    assert _run_backup(base_args, "short").returncode == 2
    assert _run_backup(base_args, "                ").returncode == 2
    assert list(out.glob("*.zip.enc")) == []
    assert legacy.read_bytes() == b"LEGACY-UNENCRYPTED-BACKUP-MUST-BE-PRESERVED"

    result = _run_backup(base_args + ["--keep", "1"], strong)
    assert result.returncode == 0, result.stderr + result.stdout
    archives = list(out.glob("chatapp-backup-*.zip.enc"))
    assert len(archives) == 1
    archive = archives[0]
    assert not list(out.glob("*.tmp")) and not (out / ".backup.lock").exists()
    assert legacy.exists() and legacy.read_bytes() == b"LEGACY-UNENCRYPTED-BACKUP-MUST-BE-PRESERVED"

    # Ciphertext is authenticated ciphertext, not a plain zip: no plaintext ZIP
    # signature or source canaries visible and missing key material.
    raw = archive.read_bytes()
    assert raw.startswith(backup_chatapp.MAGIC)
    assert b"PK\x03\x04" not in raw[:64]
    assert b"BACKUP-PLAINTEXT-CANARY" not in raw and b"UPLOAD-PLAINTEXT-CANARY" not in raw
    assert strong.encode() not in raw

    # Correct key decrypts, restores zip/db/uploads, and verifies contents.
    restored = tmp_path / "restored.zip"
    dec = _run_backup(["--decrypt", str(archive), "--output", str(restored)], strong)
    assert dec.returncode == 0, dec.stderr + dec.stdout
    with zipfile.ZipFile(restored) as zf:
        assert zf.testzip() is None
        names = set(zf.namelist())
        assert {"chat.db", "manifest.json", "uploads/pic.bin"} <= names
        manifest = json.loads(zf.read("manifest.json"))
        assert manifest["encrypted"] is True and manifest["format"] == 2
        restored_db = tmp_path / "_check.db"
        restored_db.write_bytes(zf.read("chat.db"))
        con = sqlite3.connect(restored_db)
        try:
            row = con.execute("SELECT value FROM secrets").fetchone()
            assert row and row[0].startswith("BACKUP-PLAINTEXT-CANARY-")
        finally:
            con.close()
        assert zf.read("uploads/pic.bin").startswith(b"UPLOAD-PLAINTEXT-CANARY-")

    # Wrong key fails and writes no output.
    wrong = tmp_path / "wrong.zip"
    bad = _run_backup(["--decrypt", str(archive), "--output", str(wrong)], "wrong-" + strong)
    assert bad.returncode == 1 and not wrong.exists()

    # Flipping ciphertext bytes is detected by GCM authentication.
    tampered_path = tmp_path / "tampered.zip.enc"
    tampered = bytearray(raw)
    tampered[-1] ^= 0x01
    tampered_path.write_bytes(bytes(tampered))
    bad2 = _run_backup(["--decrypt", str(tampered_path), "--output", str(wrong)], strong)
    assert bad2.returncode == 1 and not wrong.exists()

    # Truncation/reordering/header tampering also fail.
    trunc_path = tmp_path / "trunc.zip.enc"
    trunc_path.write_bytes(raw[: len(raw) // 2])
    assert _run_backup(["--decrypt", str(trunc_path), "--output", str(wrong)], strong).returncode == 1
    header_tamper = tmp_path / "header.zip.enc"
    ht = bytearray(raw)
    ht[backup_chatapp.MAGIC.__len__() + 4 + 5] ^= 0x01
    header_tamper.write_bytes(bytes(ht))
    assert _run_backup(["--decrypt", str(header_tamper), "--output", str(wrong)], strong).returncode == 1
    assert not wrong.exists()

    # Key file works and weak key file is refused.
    key_file = tmp_path / "backup.key"
    key_file.write_text("short\n", encoding="utf-8")
    assert _run_backup(base_args + ["--key-file", str(key_file)], None).returncode == 2
    key_file.write_text(strong + "\n", encoding="utf-8")
    out2 = tmp_path / "backups2"
    assert _run_backup(["--db", str(db), "--uploads", str(uploads), "--out", str(out2),
                        "--quiet", "--key-file", str(key_file)], None).returncode == 0
    assert len(list(out2.glob("*.zip.enc"))) == 1


def test_h08_backup_pruning_never_deletes_legacy_zip(tmp_path):
    db, uploads, out, legacy = _make_backup_source(tmp_path)
    strong = "backup-prune-passphrase-" + uuid.uuid4().hex
    # Seed older encrypted archives with distinct mtimes so keep=1 prunes them.
    for i in range(2):
        old = out / f"chatapp-backup-2026010{i + 1}-000000.zip.enc"
        old.write_bytes(b"old-encrypted-" + str(i).encode())
        os.utime(old, (time.time() - 1000 - i, time.time() - 1000 - i))
    res = _run_backup(["--db", str(db), "--uploads", str(uploads), "--out", str(out),
                       "--quiet", "--keep", "1"], strong)
    assert res.returncode == 0, res.stderr + res.stdout
    assert len(list(out.glob("chatapp-backup-*.zip.enc"))) == 1
    assert legacy.exists() and legacy.read_bytes() == b"LEGACY-UNENCRYPTED-BACKUP-MUST-BE-PRESERVED"


# ---------------------------------------------------------------------------
# Frontend logic (Node VM) for H-02/H-03/H-07/M-02/M-03/M-04 client pieces
# ---------------------------------------------------------------------------

def test_frontend_e2ee_directory_cache_and_lock_logic_with_node():
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed; browser E2EE tests cover the frontend path")
    script = BASE / "tests" / "frontend_e2ee_logic_checks.mjs"
    checked = subprocess.run([node, str(script)], cwd=str(BASE), capture_output=True,
                             text=True, timeout=120)
    assert checked.returncode == 0, checked.stdout + checked.stderr
    assert "FRONTEND_E2EE_LOGIC_OK" in checked.stdout


# ---------------------------------------------------------------------------
# Windows/native client hardening (Phase 9/12): TLS verification, WS ticket
# subprotocol, trusted-device token handling, and native rich-text escaping.
# ---------------------------------------------------------------------------

def test_native_client_tls_ws_ticket_dpapi_and_rich_text_controls(client):
    src = ROOT / "cpp_frontend" / "src"
    api_cpp = (src / "network" / "ApiClient.cpp").read_text(encoding="utf-8")
    ws_cpp = (src / "network" / "WebSocketClient.cpp").read_text(encoding="utf-8")
    ws_h = (src / "network" / "WebSocketClient.h").read_text(encoding="utf-8")
    main_cpp = (src / "ui" / "MainWindow.cpp").read_text(encoding="utf-8")
    shell_cpp = (src / "ui" / "WebShellWindow.cpp").read_text(encoding="utf-8")
    msg_cpp = (src / "ui" / "MessageWidget.cpp").read_text(encoding="utf-8")
    md_cpp = (src / "utils" / "MarkdownRenderer.cpp").read_text(encoding="utf-8")
    settings_cpp = (src / "utils" / "Settings.cpp").read_text(encoding="utf-8")
    cmake = (ROOT / "cpp_frontend" / "CMakeLists.txt").read_text(encoding="utf-8")

    # TLS certificate/hostname failures must never be ignored by API or socket.
    assert "ignoreSslErrors" not in api_cpp
    assert "ignoreSslErrors" not in ws_cpp
    assert "TLS certificate verification failed" in api_cpp
    assert "TLS certificate verification failed" in ws_cpp

    # The native client obtains a single-use ticket, sends it only as the
    # Sec-WebSocket-Protocol value, and refreshes it for automatic reconnects.
    assert "createWsTicket" in api_cpp and "/auth/ws-ticket" in api_cpp
    assert "Sec-WebSocket-Protocol" in ws_cpp
    assert 'QByteArray("chatapp.v1.") + ticket.toUtf8()' in ws_cpp
    assert "reconnectRequested" in ws_h and "reconnectRequested" in ws_cpp
    assert 'addQueryItem("token"' not in main_cpp
    assert 'query.addQueryItem("token"' not in main_cpp
    assert "?token=" not in main_cpp
    assert "connectWebSocket" in main_cpp
    assert "Sec-WebSocket-Protocol" not in (src / "ui" / "MainWindow.cpp").read_text(encoding="utf-8")
    assert "connectWebSocket(false)" in main_cpp

    # Remembered-device token travels in a header, not the URL query.
    assert "X-ChatApp-Device-Token" in api_cpp
    assert 'endpoint += "?current_token="' not in api_cpp

    # Trusted-device tokens are DPAPI-protected at rest; legacy plaintext
    # entries are migrated/removed and never newly written.
    assert "CryptProtectData" in settings_cpp
    assert "CryptUnprotectData" in settings_cpp
    assert 'm_settings.setValue("trusted_token/"' not in settings_cpp
    assert "Crypt32" in cmake
    assert "src/utils/Settings.cpp" in cmake

    # No built-in dev credentials are embedded or displayed by the shell.
    assert "dev_testing" not in shell_cpp
    assert "424242" not in shell_cpp
    assert "CHATAPP_DEV_TESTING_PASSWORD" not in shell_cpp
    assert "Password: <b>" not in shell_cpp

    # Native RichText paths escape untrusted embed/reply text and only allow
    # http(s) markdown links (no javascript:/file:/data: anchors).
    assert "emb.title.toHtmlEscaped()" in msg_cpp
    assert "emb.description.toHtmlEscaped()" in msg_cpp
    assert "author.toHtmlEscaped()" in msg_cpp
    assert "toHtmlEscaped()" in msg_cpp
    assert "safeWebUrl" in md_cpp and "https?://" in md_cpp
    assert "autoLinkBareUrls" in md_cpp

    # Backend header transport: current trusted device is marked via header;
    # legacy query is still accepted for old clients, with header precedence.
    user = register(client, "native")
    now = models.utcnow()
    token = security.generate_device_token()
    device = models.TrustedDevice(
        user_id=user["id"],
        token_hash=security.hash_device_token(token),
        name="Native client test",
        created_at=now,
        expires_at=now + timedelta(days=30),
    )
    db = SessionLocal()
    try:
        db.add(device)
        db.commit()
        db.refresh(device)
        device_id = device.id
    finally:
        db.close()

    by_header = client.get(
        f"{API}/auth/devices",
        headers={**user["headers"], "X-ChatApp-Device-Token": token},
    )
    assert by_header.status_code == 200, by_header.text
    assert next(d for d in by_header.json()["devices"] if d["id"] == device_id)["is_current"] is True

    legacy_query = client.get(
        f"{API}/auth/devices",
        params={"current_token": token},
        headers=user["headers"],
    )
    assert legacy_query.status_code == 200, legacy_query.text
    assert next(d for d in legacy_query.json()["devices"] if d["id"] == device_id)["is_current"] is True

    header_wins = client.get(
        f"{API}/auth/devices",
        params={"current_token": token},
        headers={**user["headers"], "X-ChatApp-Device-Token": "wrong-token"},
    )
    assert header_wins.status_code == 200
    assert next(d for d in header_wins.json()["devices"] if d["id"] == device_id)["is_current"] is False
