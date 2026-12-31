"""Browser regression checks for security UI/sanitizer behavior.

Requires the isolated E2EE test server and two fresh headless Chrome profiles
with remote debugging on ports 9239/9240 (override with SECURITY_UI_CDP_A/B).
Never points at the live server or live database.
"""
from __future__ import annotations

import json
import os
import time
import uuid

from browser_e2ee_e2e import (
    FakeDevice, Page, api, device_payload, login, open_dm,
)


def main():
    port_a = int(os.environ.get("SECURITY_UI_CDP_A", "9239"))
    port_b = int(os.environ.get("SECURITY_UI_CDP_B", "9240"))
    suffix = time.strftime("%H%M%S") + uuid.uuid4().hex[:4]
    password = "test-pass-123!"
    users = {}
    for who in ("sec_alice", "sec_bob"):
        uname = f"{who}_{suffix}"
        data = api("POST", "/auth/register", {
            "username": uname, "email": f"{uname}@example.com", "password": password,
        })
        users[who] = {"id": data["user"]["id"], "username": uname, "token": data["access_token"]}
    alice, bob = users["sec_alice"], users["sec_bob"]
    dm_id = api("POST", "/dms", {"user_id": bob["id"]}, token=alice["token"])["id"]
    pa, pb = Page("sec_alice", port_a), Page("sec_bob", port_b)
    try:
        login(pa, alice["username"], password)
        login(pb, bob["username"], password)
        pa.eval("window.confirm = () => true; true")
        pb.eval("window.confirm = () => true; true")
        open_dm(pa, dm_id)
        open_dm(pb, dm_id)
        # First-contact Bob device is TOFU-approved and sendable.
        pa.wait(
            "(() => { const s = window.ChatAppE2EE.getPeerSecurity(" + json.dumps(bob["id"]) +
            "); return s.devices.length === 1 && s.status === 'unverified'; })()",
            15, "baseline TOFU device",
        )
        pa.wait("!document.querySelector('#sendBtn').disabled", 8, "baseline send enabled")

        # A later new device for Bob must require explicit approval in the UI.
        new_dev = FakeDevice("dev-" + uuid.uuid4().hex[:16], "Bob new phone")
        reg = api("POST", "/e2ee/devices", device_payload(bob["id"], new_dev), token=bob["token"])
        assert reg["device"]["key_version"] == 1
        open_dm(pa, dm_id)
        pa.wait(
            "window.ChatAppE2EE.getPeerSecurity(" + json.dumps(bob["id"]) +
            ").status === 'pending_approval'",
            15, "Alice detects pending new device",
        )
        assert pa.eval("document.querySelector('#sendBtn').disabled") is True
        banner = pa.eval("document.querySelector('#e2eeBanner').textContent")
        assert "new device appeared" in banner.lower(), banner
        pa.click("#e2eeBadge")
        pa.wait(
            "document.querySelector('#securityBody').textContent.includes('New device - approval required') && "
            "!!document.querySelector('#securityBody [data-e2ee-action=\"approve\"]')",
            12, "pending device approval modal",
        )
        # Sending remains blocked until approval is clicked.
        before = len(api("GET", f"/dms/{dm_id}/messages", token=bob["token"])["messages"])
        pa.set_input("#composerInput", "PENDING-BLOCKED-" + uuid.uuid4().hex[:8])
        pa.click("#sendBtn")
        time.sleep(0.4)
        after = len(api("GET", f"/dms/{dm_id}/messages", token=bob["token"])["messages"])
        assert after == before, (before, after)
        pa.click('#securityBody [data-e2ee-action="approve"]')
        pa.wait(
            "(() => { const s = window.ChatAppE2EE.getPeerSecurity(" + json.dumps(bob["id"]) +
            "); return s.status === 'unverified' && !s.pendingApproval && s.devices.length === 2; })()",
            15, "new device approved",
        )
        pa.wait("!document.querySelector('#sendBtn').disabled", 8, "send re-enabled after approval")
        pa.click("#securityClose")

        # Client-side inert-template allowlist sanitizers reject XSS vectors.
        san = pa.eval_async(
            "const html = sanitizeCutsceneHtml("
            "\"<div onclick='alert(1)'><script>alert(2)</script><img src=x onerror='alert(3)'>"
            "<svg onload='alert(4)'></svg><a href='javascript:alert(5)'>bad</a>"
            "<a href='java&#x09;script:alert(6)'>bad2</a><strong>safe</strong></div>\");"
            "const css = sanitizeCutsceneCss("
            "\"@import url(https://evil.example/a.css); background:url(javascript:alert(1));"
            " width: expression(alert(2)); color: red;\");"
            "const cssEsc = sanitizeCutsceneCss(\"background:\\\\75 rl(javascript:alert(1)); color: blue\");"
            "const safeHtml = sanitizeCutsceneHtml("
            "\"<div class='box'><strong>Hello</strong><a href='https://example.com' target='_blank' rel='opener'>Link</a></div>\");"
            "return {html, css, cssEsc, safeHtml};"
        )
        low = san["html"].lower()
        for bad in ("<script", "<svg", "<img", "onclick=", "onerror=", "onload=", "javascript:"):
            assert bad not in low, (bad, san["html"])
        assert "<strong>safe</strong>" in san["html"]
        assert "javascript:" not in san["css"].lower() and "url(" not in san["css"].lower()
        assert "@import" not in san["css"].lower() and "expression(" not in san["css"].lower()
        assert "color: red" in san["css"]
        assert "url(" not in san["cssEsc"].lower() and "javascript:" not in san["cssEsc"].lower()
        assert "<strong>Hello</strong>" in san["safeHtml"]
        assert 'href="https://example.com"' in san["safeHtml"]
        assert 'rel="noopener noreferrer"' in san["safeHtml"]
        print("BROWSER_SECURITY_UI_OK")
    finally:
        pa.close()
        pb.close()


if __name__ == "__main__":
    main()
