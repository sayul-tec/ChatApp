"""Real-browser end-to-end verification for ChatApp E2EE (Olm / vodozemac).

Requires an isolated server running with a TEMPORARY database (never the live
database) and three Chrome instances with remote debugging enabled:
  * 9234 = Alice (profile A)
  * 9235 = Bob device 1 (profile B)
  * 9236 = Bob device 2 (profile C)

Defaults: http://127.0.0.1:8105. Override with E2EE_TEST_PORT.
"""
from __future__ import annotations

import base64
import json
import os
import random
import sqlite3
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from urllib.parse import quote

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey
from websockets.sync.client import connect

PORT = int(os.environ.get("E2EE_TEST_PORT", "8105"))
API = f"http://127.0.0.1:{PORT}/api/v1"
WEB = f"http://127.0.0.1:{PORT}/web/"
CDP_PORTS = {"alice": 9234, "bob1": 9235, "bob2": 9236}
# Must match the isolated server's operator-provided DB path (never live).
DB_PATH = os.environ.get(
    "E2EE_TEST_DB",
    r"C:\Users\User\AppData\Local\Temp\opencode\e2ee_ui_test.db",
)
SERVER_OUT_LOG = os.environ.get(
    "E2EE_TEST_SERVER_OUT",
    r"C:\Users\User\AppData\Local\Temp\opencode\e2ee_ui_server.out.log",
)


def api(method, path, body=None, token=None, expect=200):
    data = None if body is None else json.dumps(body).encode("utf-8")
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    req = urllib.request.Request(API + path, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=15) as res:
            raw = res.read().decode("utf-8")
            payload = json.loads(raw) if raw else None
            code = res.status
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "replace")
        try:
            payload = json.loads(raw)
        except ValueError:
            payload = raw
        code = exc.code
    if code != expect:
        raise AssertionError(f"{method} {path}: expected {expect}, got {code}: {payload}")
    return payload


class Page:
    def __init__(self, name, port):
        self.name = name
        self.port = port
        self.messages = []
        self.next_id = 0
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/json/new?{quote(WEB)}", method="PUT"
        )
        with urllib.request.urlopen(req, timeout=10) as res:
            target = json.loads(res.read().decode("utf-8"))
        self.target_id = target["id"]
        self.ws = connect(target["webSocketDebuggerUrl"], max_size=50 * 1024 * 1024)
        self.cdp("Page.enable")
        self.cdp("Runtime.enable")
        self.cdp("Log.enable")
        self.cdp("Network.enable")
        self.cdp("Emulation.setDeviceMetricsOverride", {
            "width": 1280, "height": 900, "deviceScaleFactor": 1, "mobile": False,
        })

    def cdp(self, method, params=None):
        self.next_id += 1
        rid = self.next_id
        self.ws.send(json.dumps({"id": rid, "method": method, "params": params or {}}))
        while True:
            msg = json.loads(self.ws.recv(timeout=30))
            if msg.get("id") == rid:
                if "error" in msg:
                    raise RuntimeError(f"CDP {method} error: {msg['error']}")
                return msg.get("result", {})
            self.messages.append(msg)

    def eval(self, expr, await_promise=False):
        result = self.cdp("Runtime.evaluate", {
            "expression": expr, "returnByValue": True, "awaitPromise": await_promise,
        })
        if result.get("exceptionDetails"):
            raise RuntimeError(f"{self.name} JS exception: {result['exceptionDetails']}")
        return result.get("result", {}).get("value")

    def eval_async(self, expr):
        return self.eval(f"(async () => {{ {expr} }})()", await_promise=True)

    def wait(self, expr, timeout=20, desc=""):
        deadline = time.time() + timeout
        last = None
        while time.time() < deadline:
            try:
                val = self.eval(expr)
                if val:
                    return val
                last = val
            except Exception as exc:
                last = exc
            time.sleep(0.12)
        raise AssertionError(f"{self.name}: timed out waiting for {desc or expr}; last={last!r}")

    def wait_async(self, expr, timeout=20, desc=""):
        deadline = time.time() + timeout
        last = None
        while time.time() < deadline:
            try:
                val = self.eval_async(expr)
                if val:
                    return val
                last = val
            except Exception as exc:
                last = exc
            time.sleep(0.15)
        raise AssertionError(f"{self.name}: timed out waiting for {desc or expr}; last={last!r}")

    def click(self, selector):
        return self.eval(
            "(() => { const el = document.querySelector(" + json.dumps(selector) +
            "); if (!el) throw new Error('missing selector ' + " + json.dumps(selector) +
            "); el.click(); return true; })()"
        )

    def set_input(self, selector, value):
        return self.eval(
            "(() => { const el = document.querySelector(" + json.dumps(selector) +
            "); if (!el) throw new Error('missing input ' + " + json.dumps(selector) +
            "); el.value = " + json.dumps(value) +
            "; el.dispatchEvent(new Event('input', {bubbles: true})); return true; })()"
        )

    def reload(self):
        self.cdp("Page.reload", {"ignoreCache": True})

    def errors(self):
        out = []
        for msg in self.messages:
            method = msg.get("method", "")
            if method == "Runtime.exceptionThrown":
                out.append(msg.get("params", {}).get("exceptionDetails"))
            elif method == "Log.entryAdded":
                entry = msg.get("params", {}).get("entry", {})
                text = entry.get("text") or ""
                url = entry.get("url") or ""
                if entry.get("level") == "error" and "favicon" not in url and "favicon" not in text:
                    out.append(entry)
        return out

    def network_blob(self):
        parts = []
        for msg in self.messages:
            method = msg.get("method", "")
            if method.startswith("Network."):
                p = msg.get("params", {})
                if method in ("Network.webSocketFrameSent", "Network.webSocketFrameReceived"):
                    parts.append((p.get("response") or {}).get("payloadData") or "")
                elif method == "Network.requestWillBeSent":
                    req = p.get("request", {})
                    parts.append((req.get("url") or "") + " " + (req.get("postData") or ""))
                elif method == "Network.responseReceived":
                    parts.append((p.get("response") or {}).get("url") or "")
        return "\n".join(parts)

    def close(self):
        try:
            req = urllib.request.Request(f"http://127.0.0.1:{self.port}/json/close/{self.target_id}")
            urllib.request.urlopen(req, timeout=3).read()
        except Exception:
            pass
        try:
            self.ws.close()
        except Exception:
            pass


def has_text(page: Page, text: str) -> bool:
    return page.eval(
        "(() => [...document.querySelectorAll('#messages .msg .msg-text')]"
        ".some((el) => el.textContent.includes(" + json.dumps(text) + ")))()"
    )


def wait_text(page: Page, text: str, timeout=20):
    page.wait(
        "(() => [...document.querySelectorAll('#messages .msg .msg-text')]"
        ".some((el) => el.textContent.includes(" + json.dumps(text) + ")))()",
        timeout, f"message text {text!r} on {page.name}",
    )


def msg_count(page: Page) -> int:
    return page.eval("document.querySelectorAll('#messages .msg').length")


def login(page: Page, username: str, password: str):
    page.wait("!!document.querySelector('#loginView') && !document.querySelector('#loginView').classList.contains('hidden')", 15, "login view")
    page.wait("typeof window.ChatApp !== 'undefined' && !!document.querySelector('#loginBtn') && typeof document.querySelector('#loginBtn').onclick === 'function'", 20, "app scripts")
    page.set_input("#loginUsername", username)
    page.set_input("#loginPassword", password)
    page.click("#loginBtn")
    page.wait(
        "state.me && state.me.username === " + json.dumps(username) +
        " && !document.querySelector('#appView').classList.contains('hidden') && state.ws && state.ws.readyState === 1",
        25, "logged in",
    )
    page.wait("state.e2eeReady === true && window.ChatAppE2EE && window.ChatAppE2EE.diagnostics().ready === true", 25, "E2EE ready")
    # boot() still loads servers/DMs and calls openInitialView() after E2EE is
    # ready; wait for its loader to finish so tests don't race the initial view.
    page.wait("document.querySelector('#fxLoader').classList.contains('hidden')", 25, "boot loader hidden")
    diag = page.eval("window.ChatAppE2EE.diagnostics()")
    assert diag["deviceId"] and diag["identityKey"] and diag["signingKey"], diag
    return diag


def open_dm(page: Page, dm_id: str):
    page.eval_async(f"await openDm({json.dumps(dm_id)}); return true;")
    page.wait(
        "state.view && state.view.kind === 'dm' && state.view.id === " + json.dumps(dm_id) +
        " && !document.querySelector('#e2eeBadge').classList.contains('hidden')",
        15, "DM open",
    )
    page.wait("state.e2eeReady === true", 10, "E2EE ready in DM")


def send_ui(page: Page, text: str):
    page.set_input("#composerInput", text)
    page.wait("!document.querySelector('#sendBtn').disabled", 10, "send button enabled")
    page.click("#sendBtn")


def latest_msg_id(page: Page, text: str) -> str:
    return page.wait(
        "(() => { const els = [...document.querySelectorAll('#messages .msg')];"
        " const el = els.reverse().find((e) => (e.querySelector('.msg-text')?.textContent || '').includes(" +
        json.dumps(text) + ")); return el ? el.dataset.id : ''; })()",
        10, f"message id for {text!r}",
    )


class FakeDevice:
    def __init__(self, device_id: str, name: str = "Rotated device"):
        self.device_id = device_id
        self.signing = Ed25519PrivateKey.generate()
        self.signing_b64 = base64.b64encode(self.signing.public_key().public_bytes(
            serialization.Encoding.Raw, serialization.PublicFormat.Raw)).decode()
        self.identity_b64 = base64.b64encode(X25519PrivateKey.generate().public_key().public_bytes(
            serialization.Encoding.Raw, serialization.PublicFormat.Raw)).decode()
        self.name = name

    def sign(self, payload: str) -> str:
        return base64.b64encode(self.signing.sign(payload.encode())).decode()


def device_payload(user_id: str, dev: FakeDevice) -> dict:
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from app import e2ee
    otk_pub = base64.b64encode(X25519PrivateKey.generate().public_key().public_bytes(
        serialization.Encoding.Raw, serialization.PublicFormat.Raw)).decode()
    otk_id = "rotated_otk_1"
    fb_pub = base64.b64encode(X25519PrivateKey.generate().public_key().public_bytes(
        serialization.Encoding.Raw, serialization.PublicFormat.Raw)).decode()
    fb_id = "rotated_fallback_1"
    return {
        "device_id": dev.device_id,
        "identity_key": dev.identity_b64,
        "signing_key": dev.signing_b64,
        "device_signature": dev.sign(e2ee.device_signing_payload(
            user_id, dev.device_id, dev.identity_b64, dev.signing_b64)),
        "device_name": dev.name,
        "one_time_keys": [{
            "key_id": otk_id, "public_key": otk_pub,
            "signature": dev.sign(e2ee.key_signing_payload(user_id, dev.device_id, "otk", otk_id, otk_pub)),
        }],
        "fallback_key": {
            "key_id": fb_id, "public_key": fb_pub,
            "signature": dev.sign(e2ee.key_signing_payload(user_id, dev.device_id, "fallback", fb_id, fb_pub)),
        },
    }


def main():
    suffix = time.strftime("%H%M%S") + uuid.uuid4().hex[:4]
    names = {"alice": f"alice_{suffix}", "bob": f"bob_{suffix}"}
    password = "test-pass-123!"
    users = {}
    for who, uname in names.items():
        data = api("POST", "/auth/register", {
            "username": uname, "email": f"{uname}@example.com", "password": password,
        })
        users[who] = {
            "id": data["user"]["id"], "username": uname,
            "token": data["access_token"], "refresh": data["refresh_token"],
        }
    alice, bob = users["alice"], users["bob"]
    dm = api("POST", "/dms", {"user_id": bob["id"]}, token=alice["token"])
    dm_id = dm["id"]
    print("== accounts and DM created ==")

    pages = {who: Page(who, port) for who, port in CDP_PORTS.items()}
    try:
        diags = {}
        diags["alice"] = login(pages["alice"], names["alice"], password)
        diags["bob1"] = login(pages["bob1"], names["bob"], password)
        # Bob's second browser/device logs into the same account.
        diags["bob2"] = login(pages["bob2"], names["bob"], password)
        assert len({diags["alice"]["deviceId"], diags["bob1"]["deviceId"], diags["bob2"]["deviceId"]}) == 3
        bob_devices = api("GET", "/e2ee/devices", token=bob["token"])["devices"]
        assert len(bob_devices) == 2, bob_devices
        print("== two Bob devices registered; all three browsers E2EE-ready ==")

        for page in pages.values():
            open_dm(page, dm_id)
        pages["alice"].wait(
            "(() => { const sec = window.ChatAppE2EE.getPeerSecurity(" + json.dumps(bob["id"]) +
            "); return sec.devices.length === 2 && sec.status === 'unverified'; })()",
            15, "Alice sees both Bob devices as unverified",
        )
        # New DM composer must be enabled (unverified keys are allowed with warning).
        assert pages["alice"].eval("document.querySelector('#sendBtn').disabled") is False
        assert "Verify" in pages["alice"].eval("document.querySelector('#e2eeBanner').textContent")

        # ---------------- send encrypted live to two Bob devices ----------------
        secret1 = "ALPHA-SECRET-" + uuid.uuid4().hex
        send_ui(pages["alice"], secret1)
        wait_text(pages["alice"], secret1)
        wait_text(pages["bob1"], secret1)
        wait_text(pages["bob2"], secret1)
        msg1_id = latest_msg_id(pages["alice"], secret1)
        # Sender echo is marked decrypted and shows the E2EE pill.
        assert pages["alice"].eval(
            "(() => { const m = state.msgs[" + json.dumps(msg1_id) +
            "]; return !!m && m._e2ee_status === 'ok' && m._plaintext === " + json.dumps(secret1) + "; })()"
        )
        assert pages["alice"].eval(
            "(() => !!document.querySelector('.msg[data-id=" + json.dumps(msg1_id) + "] .e2ee-pill'))()"
        )
        # Both Bob devices decrypted independently.
        for who in ("bob1", "bob2"):
            assert pages[who].eval(
                "(() => { const m = state.msgs[" + json.dumps(msg1_id) +
                "]; return !!m && m.e2ee && m._e2ee_status === 'ok' && m._plaintext === " + json.dumps(secret1) + "; })()"
            )
        # Server history/API is ciphertext-only.
        history = api("GET", f"/dms/{dm_id}/messages", token=bob["token"])
        assert secret1 not in json.dumps(history)
        assert history["messages"][0]["content"] == ""
        assert history["messages"][0]["protocol_version"] == 1
        recipient_devices = {e["recipient_device_id"] for e in history["messages"][0]["e2ee"]["envelopes"]}
        assert {diags["bob1"]["deviceId"], diags["bob2"]["deviceId"], diags["alice"]["deviceId"]} <= recipient_devices

        # No plaintext at rest in raw SQLite or in browser network/storage.
        raw_db = "\n".join(sqlite3.connect(DB_PATH).iterdump())
        assert secret1 not in raw_db
        for who, page in pages.items():
            assert secret1 not in (page.network_blob() or ""), f"plaintext leaked on network events for {who}"
            storage = page.eval_async(
                "const s = JSON.stringify(localStorage) + JSON.stringify(sessionStorage);"
                " const idb = await new Promise((resolve) => {"
                "   const req = indexedDB.open('chatapp-e2ee-v1');"
                "   req.onsuccess = () => { const db = req.result; const tx = db.transaction('vaults','readonly');"
                "     const g = tx.objectStore('vaults').getAll(); g.onsuccess = () => resolve(JSON.stringify(g.result));"
                "     g.onerror = () => resolve(''); }; req.onerror = () => resolve('');"
                " }); return s + idb;"
            )
            assert secret1 not in storage, f"plaintext stored unencrypted in {who} browser storage"
        print("== live encrypted message decrypted on 2 recipient devices; no server/network/storage plaintext ==")

        # ---------------- replies and authenticated metadata ----------------
        secret2 = "BRAVO-REPLY-" + uuid.uuid4().hex
        pages["bob1"].click(f'.msg[data-id="{msg1_id}"] [data-tool="reply"]')
        send_ui(pages["bob1"], secret2)
        wait_text(pages["alice"], secret2)
        wait_text(pages["bob2"], secret2)
        msg2_id = latest_msg_id(pages["bob1"], secret2)
        for who in ("alice", "bob2"):
            pages[who].wait(
                "(() => { const q = document.querySelector('.msg[data-id=" + json.dumps(msg2_id) +
                "] .reply-quote'); return !!q && q.textContent.includes(" + json.dumps(secret1) + "); })()",
                12, f"reply quote rendered on {who}",
            )
            assert pages[who].eval("state.msgs[" + json.dumps(msg2_id) + "].reply_to_id") == msg1_id

        secret3 = "CHARLIE-REPLY-" + uuid.uuid4().hex
        pages["alice"].click(f'.msg[data-id="{msg2_id}"] [data-tool="reply"]')
        send_ui(pages["alice"], secret3)
        for who in ("bob1", "bob2"):
            wait_text(pages[who], secret3)
        msg3_id = latest_msg_id(pages["alice"], secret3)
        for who in ("bob1", "bob2"):
            pages[who].wait(
                "(() => { const q = document.querySelector('.msg[data-id=" + json.dumps(msg3_id) +
                "] .reply-quote'); return !!q && q.textContent.includes(" + json.dumps(secret2) + "); })()",
                12, f"second reply quote rendered on {who}",
            )
        print("== replies decrypted; quoted text comes from local decryption ==")

        # ---------------- feature guards in encrypted DMs ----------------
        for tool in ("edit", "forward", "save", "thread"):
            assert pages["alice"].eval(
                "(() => document.querySelector('.msg[data-id=" + json.dumps(msg3_id) +
                "] [data-tool=\"" + tool + "\"]') === null)()"
            ), tool
        attach_result = pages["alice"].eval_async(
            "const f = new File(['hello'], 'x.txt', {type:'text/plain'});"
            " const ok = await addAttachmentFile(f);"
            " return {ok, count: state.attachments.length, toast: document.querySelector('#toasts').textContent};"
        )
        assert attach_result["ok"] is False and attach_result["count"] == 0
        assert "attachments" in attach_result["toast"].lower()
        count_before_ai = msg_count(pages["alice"])
        pages["alice"].set_input("#composerInput", "/ai should not run in encrypted DM")
        pages["alice"].click("#sendBtn")
        pages["alice"].wait("document.querySelector('#toasts').textContent.includes('scion')", 8, "AI blocked toast")
        time.sleep(0.4)
        assert msg_count(pages["alice"]) == count_before_ai

        # ---------------- manual verification ----------------
        pages["alice"].click("#e2eeBadge")
        pages["alice"].wait("!document.querySelector('#securityModal').classList.contains('hidden')", 8, "security modal")
        pages["alice"].wait("document.querySelector('#securityBody').textContent.includes('Your device')", 12, "modal content")
        assert pages["alice"].eval("document.querySelectorAll('#securityBody [data-e2ee-action=\"verify\"]').length") == 2
        pages["alice"].eval("window.confirm = () => true; true")
        for _ in range(2):
            pages["alice"].click('#securityBody [data-e2ee-action="verify"]')
            time.sleep(0.5)
        pages["alice"].wait(
            "window.ChatAppE2EE.getPeerSecurity(" + json.dumps(bob["id"]) + ").status === 'verified'", 12, "both devices verified"
        )
        pages["alice"].wait("document.querySelector('#e2eeBanner').classList.contains('hidden')", 8, "banner hidden when verified")
        assert "Verified" in pages["alice"].eval("document.querySelector('#e2eeBadge').textContent")
        pages["alice"].click("#securityClose")

        # ---------------- reload & local decrypted cache ----------------
        pages["alice"].reload()
        pages["alice"].wait(
            "state.me && state.me.username === " + json.dumps(names["alice"]) +
            " && state.e2eeReady === true && state.ws && state.ws.readyState === 1 && "
            "document.querySelector('#fxLoader').classList.contains('hidden')",
            30, "Alice reopened after reload",
        )
        pages["alice"].eval("window.confirm = () => true; true")
        open_dm(pages["alice"], dm_id)
        for secret in (secret1, secret2, secret3):
            wait_text(pages["alice"], secret, 15)
        diag_after = pages["alice"].eval("window.ChatAppE2EE.diagnostics()")
        assert diag_after["deviceId"] == diags["alice"]["deviceId"]
        assert diag_after["cachedMessages"] >= 3
        # Outgoing ciphertext freshness across messages.
        hist = api("GET", f"/dms/{dm_id}/messages", token=bob["token"])["messages"]
        assert len(hist) == 3
        bodies_by_bob_dev = {}
        for m in hist:
            for env in m["e2ee"]["envelopes"]:
                if env["recipient_device_id"] == diags["bob1"]["deviceId"]:
                    bodies_by_bob_dev.setdefault(m["id"], env["body"])
        assert len(set(bodies_by_bob_dev.values())) == 3
        assert len({m["id"] for m in hist}) == 3
        print("== reload decrypts history from encrypted local cache; nonces/ciphertexts fresh ==")

        # ---------------- tamper / replay / metadata protections (module) ----------------
        tamper = pages["alice"].eval_async(
            "const orig = state.msgs[" + json.dumps(msg2_id) + "];"
            " const c = JSON.parse(JSON.stringify(orig));"
            " c.id = 'a'.repeat(32); c.e2ee.message_id = c.id; c.e2ee.envelopes[0].body = btoa('tampered-body');"
            " delete c._e2ee_status; delete c._plaintext;"
            " return await window.ChatAppE2EE.decryptMessage(c);"
        )
        assert tamper["status"] == "error" and tamper["code"] == "AUTH_FAILED", tamper
        meta_bad = pages["alice"].eval_async(
            "const orig = state.msgs[" + json.dumps(msg2_id) + "];"
            " const c = JSON.parse(JSON.stringify(orig));"
            " c.dm_id = 'wrongdm';"
            " return await window.ChatAppE2EE.decryptMessage(c);"
        )
        assert meta_bad["status"] == "error" and meta_bad["code"] == "INVALID_ENVELOPE", meta_bad
        # Real Olm replay: forget the local cached plaintext, then try to decrypt
        # the same prekey ciphertext again in Bob's first device.
        replay = pages["bob1"].eval_async(
            "const orig = state.msgs[" + json.dumps(msg1_id) + "];"
            " const c = JSON.parse(JSON.stringify(orig));"
            " delete c._e2ee_status; delete c._plaintext; delete c._e2ee_reply_to;"
            " await window.ChatAppE2EE.forgetMessages([" + json.dumps(msg1_id) + "]);"
            " return await window.ChatAppE2EE.decryptMessage(c);"
        )
        assert replay["status"] == "error" and replay["code"] == "DECRYPT_FAILED", replay
        print("== tampered signature rejected; cache metadata mismatch rejected; Olm replay rejected ==")

        # ---------------- legacy plaintext history remains labelled ----------------
        legacy_secret = "LEGACY-PLAINTEXT-" + uuid.uuid4().hex
        legacy_id = uuid.uuid4().hex
        con = sqlite3.connect(DB_PATH)
        try:
            con.execute(
                "INSERT INTO messages (id, dm_id, author_id, content, protocol_version, sender_device_id, e2ee_sent_at, type, is_pinned, forwarded_from, forwarded_from_id, created_at) "
                "VALUES (?, ?, ?, ?, 0, '', '', 'default', 0, '', '', datetime('now'))",
                (legacy_id, dm_id, bob["id"], legacy_secret),
            )
            con.commit()
        finally:
            con.close()
        open_dm(pages["alice"], dm_id)
        wait_text(pages["alice"], legacy_secret)
        pages["alice"].wait(
            "(() => { const el = document.querySelector('.msg[data-id=" + json.dumps(legacy_id) +
            "]'); return !!el && !!el.querySelector('.legacy-pill') && el.textContent.includes('not E2EE'); })()",
            10, "legacy label",
        )
        print("== legacy plaintext history preserved and explicitly labelled not E2EE ==")

        # ---------------- key change warning & block ----------------
        bob_dev1_id = diags["bob1"]["deviceId"]
        rotated = FakeDevice(bob_dev1_id, "Rotated Bob browser")
        reg = api("POST", "/e2ee/devices", device_payload(bob["id"], rotated), token=bob["token"])
        assert reg["device"]["key_version"] == 2 and reg["device"]["keys_changed"] is True
        open_dm(pages["alice"], dm_id)
        pages["alice"].wait(
            "window.ChatAppE2EE.getPeerSecurity(" + json.dumps(bob["id"]) + ").status === 'changed'",
            15, "Alice detects Bob key change",
        )
        assert pages["alice"].eval("document.querySelector('#sendBtn').disabled") is True
        assert "Security key changed" in pages["alice"].eval("document.querySelector('#e2eeBanner').textContent")
        count_before = len(api("GET", f"/dms/{dm_id}/messages", token=bob["token"])["messages"])
        blocked = pages["alice"].eval_async(
            "state.replyTo = null; const el = document.querySelector('#composerInput');"
            " el.value = 'SHOULD-NOT-SEND-' + Date.now();"
            " await sendMessage();"
            " return { count: Object.keys(state.msgs).length, toasts: document.querySelector('#toasts').textContent };"
        )
        time.sleep(0.4)
        count_after = len(api("GET", f"/dms/{dm_id}/messages", token=bob["token"])["messages"])
        assert count_after == count_before
        assert "SHOULD-NOT-SEND" not in json.dumps(api("GET", f"/dms/{dm_id}/messages", token=bob["token"]))
        pages["alice"].click("#e2eeBadge")
        pages["alice"].wait(
            "document.querySelector('#securityBody').textContent.includes('Key changed') && "
            "!!document.querySelector('#securityBody [data-e2ee-action=\"accept\"]')",
            10, "key change review modal",
        )
        pages["alice"].click('#securityBody [data-e2ee-action="accept"]')
        time.sleep(0.8)
        pages["alice"].wait(
            "window.ChatAppE2EE.getPeerSecurity(" + json.dumps(bob["id"]) + ").status !== 'changed' && "
            "window.ChatAppE2EE.getPeerSecurity(" + json.dumps(bob["id"]) + ").status === 'unverified'",
            15, "key change accepted, unverified",
        )
        pages["alice"].wait("document.querySelector('#sendBtn').disabled === false", 8, "send re-enabled after accept")
        pages["alice"].click("#securityClose")
        print("== key change blocked sending and required explicit review ==")

        # ---------------- revoked peer devices disappear / block sending ----------------
        api("DELETE", f"/e2ee/devices/{bob_dev1_id}", token=bob["token"])
        api("DELETE", f"/e2ee/devices/{diags['bob2']['deviceId']}", token=bob["token"])
        open_dm(pages["alice"], dm_id)
        pages["alice"].wait(
            "window.ChatAppE2EE.getPeerSecurity(" + json.dumps(bob["id"]) + ").status === 'no_keys'",
            15, "Alice sees peer has no active devices",
        )
        assert pages["alice"].eval("document.querySelector('#sendBtn').disabled") is True
        assert "Waiting for" in pages["alice"].eval("document.querySelector('#e2eeBanner').textContent")
        print("== revoked peer devices drop out of active directory and disable sending ==")

        # ---------------- server log plaintext check ----------------
        if os.path.exists(SERVER_OUT_LOG):
            log_text = Path(SERVER_OUT_LOG).read_text(encoding="utf-8", errors="replace")
            for secret in (secret1, secret2, secret3):
                assert secret not in log_text
        print("== server log contains no DM plaintext ==")

        errs = {who: pages[who].errors() for who in pages}
        for who, e in errs.items():
            if e:
                print(f"console/errors on {who}: {json.dumps(e, default=str)[:2500]}")
        print("BROWSER_E2EE_E2E_OK")
    finally:
        for page in pages.values():
            page.close()


if __name__ == "__main__":
    main()
