"""Browser test: simultaneous first messages in both directions (Olm session race).

Uses two fresh browser profiles/ports and two brand-new accounts so neither
side has an existing Olm session. Requires the isolated E2EE test server.
Override ports with E2EE_SIM_CDP_A / E2EE_SIM_CDP_B.
"""
from __future__ import annotations

import json
import os
import time
import uuid

from browser_e2ee_e2e import (
    Page, api, login, open_dm, send_ui, wait_text, has_text, msg_count,
)


def main():
    port_a = int(os.environ.get("E2EE_SIM_CDP_A", "9237"))
    port_b = int(os.environ.get("E2EE_SIM_CDP_B", "9238"))
    suffix = time.strftime("%H%M%S") + uuid.uuid4().hex[:4]
    password = "test-pass-123!"
    users = {}
    for who in ("sim_a", "sim_b"):
        uname = f"{who}_{suffix}"
        data = api("POST", "/auth/register", {
            "username": uname, "email": f"{uname}@example.com", "password": password,
        })
        users[who] = {"id": data["user"]["id"], "username": uname, "token": data["access_token"]}
    a, b = users["sim_a"], users["sim_b"]
    dm_id = api("POST", "/dms", {"user_id": b["id"]}, token=a["token"])["id"]

    pa, pb = Page("sim_a", port_a), Page("sim_b", port_b)
    try:
        da = login(pa, a["username"], password)
        db = login(pb, b["username"], password)
        open_dm(pa, dm_id)
        open_dm(pb, dm_id)
        # Both peers' devices are known, but no Olm session exists yet.
        pa.wait(
            "window.ChatAppE2EE.getPeerSecurity(" + json.dumps(b["id"]) +
            ").devices.length === 1 && window.ChatAppE2EE.diagnostics().sessions === 0",
            15, "Alice ready with no sessions",
        )
        pb.wait(
            "window.ChatAppE2EE.getPeerSecurity(" + json.dumps(a["id"]) +
            ").devices.length === 1 && window.ChatAppE2EE.diagnostics().sessions === 0",
            15, "Bob ready with no sessions",
        )

        # Start both first sends without waiting for either to finish. Each
        # browser independently creates an outbound Olm prekey session before
        # it can receive the other side's first encrypted message.
        sec_a = "SIMULTANEOUS-A-" + uuid.uuid4().hex
        sec_b = "SIMULTANEOUS-B-" + uuid.uuid4().hex
        pa.set_input("#composerInput", sec_a)
        pb.set_input("#composerInput", sec_b)
        pa.wait("!document.querySelector('#sendBtn').disabled", 8, "A send enabled")
        pb.wait("!document.querySelector('#sendBtn').disabled", 8, "B send enabled")
        pa.eval("document.querySelector('#sendBtn').click(); true")
        pb.eval("document.querySelector('#sendBtn').click(); true")

        for page in (pa, pb):
            wait_text(page, sec_a, 20)
            wait_text(page, sec_b, 20)
        # Each side should now hold its own outbound session and the peer's
        # inbound session for the peer device (plus its self-device session).
        for page in (pa, pb):
            diag = page.eval("window.ChatAppE2EE.diagnostics()")
            assert diag["sessions"] >= 3, diag
        print("== simultaneous prekey initiation: both first messages decrypted ==")

        # Follow-up traffic both ways must converge on the same canonical
        # session and keep working in both directions.
        follow_a = "FOLLOWUP-A-" + uuid.uuid4().hex
        follow_b = "FOLLOWUP-B-" + uuid.uuid4().hex
        send_ui(pa, follow_a)
        send_ui(pb, follow_b)
        for page in (pa, pb):
            wait_text(page, follow_a, 20)
            wait_text(page, follow_b, 20)
        print("== follow-up messages both ways work after session race ==")

        # Out-of-order delivery inside an established Olm ratchet: encrypt three
        # messages on Alice in order, then decrypt them on Bob in order 3, 1, 2.
        ooo = [f"OOO-{i}-{uuid.uuid4().hex}" for i in (1, 2, 3)]
        payloads = pa.eval_async(
            "const dm = { id: " + json.dumps(dm_id) + ", participant_ids: " +
            json.dumps([a["id"], b["id"]]) + " };\n"
            "const out = [];\n"
            "for (const text of " + json.dumps(ooo) + ") out.push(await ChatAppE2EE.encryptDmMessage(dm, text));\n"
            "return out;\n"
        )
        bob_device = pb.eval("ChatAppE2EE.getDeviceId()")
        msgs = []
        for payload in payloads:
            env = [e for e in payload["envelopes"]
                   if e["recipient_user_id"] == b["id"] and e["recipient_device_id"] == bob_device]
            assert len(env) == 1, payload
            msgs.append({
                "id": payload["message_id"], "dm_id": dm_id, "author_id": a["id"],
                "content": "", "protocol_version": 1, "sender_device_id": payload["sender_device_id"],
                "e2ee": {
                    "version": 1, "protocol": payload["protocol"],
                    "sender_user_id": a["id"], "sender_device_id": payload["sender_device_id"],
                    "message_id": payload["message_id"], "sent_at": payload["sent_at"],
                    "envelopes": payload["envelopes"],
                },
            })
        results = pb.eval_async(
            "const msgs = " + json.dumps(msgs) + ";\n"
            "const out = [];\n"
            "for (const idx of [2, 0, 1]) out.push([idx, await ChatAppE2EE.decryptMessage(msgs[idx])]);\n"
            "return out.map(([idx, r]) => ({ idx, status: r.status, content: r.content || r.message || '' }));\n"
        )
        for item, expected_idx in zip(results, [2, 0, 1]):
            assert item["status"] == "ok", item
            assert item["content"] == ooo[expected_idx], item
        print("== out-of-order ratchet messages decrypted (3, 1, 2) ==")

        # Reload both and verify all messages from encrypted local cache.
        for page in (pa, pb):
            page.reload()
        for page, user in ((pa, a), (pb, b)):
            page.wait(
                "state.me && state.me.username === " + json.dumps(user["username"]) +
                " && state.e2eeReady === true && state.ws && state.ws.readyState === 1 && "
                "document.querySelector('#fxLoader').classList.contains('hidden')",
                30, f"{user['username']} reloaded",
            )
            open_dm(page, dm_id)
            for text in (sec_a, sec_b, follow_a, follow_b):
                wait_text(page, text, 15)
        assert msg_count(pa) == 4 and msg_count(pb) == 4
        errs = {p.name: p.errors() for p in (pa, pb)}
        for name, e in errs.items():
            if e:
                print(f"console/errors on {name}: {json.dumps(e, default=str)[:2000]}")
        print("SIMULTANEOUS_E2EE_OK")
    finally:
        pa.close()
        pb.close()


if __name__ == "__main__":
    main()
