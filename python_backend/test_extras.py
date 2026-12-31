"""Tests for the "add more stuff" batch (2026-10-16, part 2):

- friends flow + friend-request inbox + notifications
- block / unblock list
- file/image attachments (upload + WS send + history + static serving)
- server icon upload
- moderator role (promote/demote) + moderator kick/ban rights
- DM read receipts ("Seen") with WS 607
- global + per-channel message search

Run with the backend up:
    python test_extras.py
Respects CHATAPP_TEST_BASE like the other suites.
"""
import asyncio
import json
import os
import sys
import urllib.error
import urllib.request
import uuid

import websockets

BASE = os.environ.get("CHATAPP_TEST_BASE", "http://localhost:8000/api/v1")
_origin = BASE[:-len("/api/v1")] if BASE.endswith("/api/v1") else BASE
WS_BASE = os.environ.get("CHATAPP_TEST_WS") or (
    _origin.replace("https://", "wss://", 1).replace("http://", "ws://", 1) + "/ws"
)

PASS = 0
FAIL = 0


def check(name: str, cond: bool):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  [OK] {name}")
    else:
        FAIL += 1
        print(f"  [FAIL] {name}")


def http(method: str, path: str, body: dict | None = None, token: str | None = None):
    url = BASE + path
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status, json.loads(resp.read().decode() or "{}")
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read().decode())
        except Exception:
            return e.code, {"detail": str(e)}


def http_get_raw(url: str):
    try:
        with urllib.request.urlopen(url, timeout=10) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as e:
        return e.code, b""


def http_multipart(path: str, token: str, field: str, filename: str,
                   data: bytes, content_type: str = "image/png"):
    boundary = "----ChatAppTest" + uuid.uuid4().hex
    body = b""
    body += f"--{boundary}\r\n".encode()
    body += f'Content-Disposition: form-data; name="{field}"; filename="{filename}"\r\n'.encode()
    body += f"Content-Type: {content_type}\r\n\r\n".encode()
    body += data + b"\r\n"
    body += f"--{boundary}--\r\n".encode()
    req = urllib.request.Request(BASE + path, data=body, method="POST")
    req.add_header("Content-Type", f"multipart/form-data; boundary={boundary}")
    req.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status, json.loads(resp.read().decode() or "{}")
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read().decode())
        except Exception:
            return e.code, {}


def register(name: str) -> tuple[str, str]:
    status, r = http("POST", "/auth/register", {
        "username": name, "email": f"{name}@test.com", "password": "password123",
    })
    assert "access_token" in r, f"register failed for {name}: {r}"
    return r["access_token"], r["user"]["id"]


async def ws_send(ws, mtype: int, payload: dict, request_id: str = ""):
    msg = {"type": mtype, "request_id": request_id or uuid.uuid4().hex,
           "timestamp": "", "payload": payload}
    await ws.send(json.dumps(msg))
    return msg["request_id"]


async def ws_recv_until(ws, predicate, timeout=6.0):
    try:
        while True:
            raw = await asyncio.wait_for(ws.recv(), timeout=timeout)
            data = json.loads(raw)
            if predicate(data):
                return data
    except asyncio.TimeoutError:
        return None


PNG_BYTES = (b"\x89PNG\r\n\x1a\n" + bytes(range(64)) + b"extras-test-image" * 8)


async def main():
    seed = uuid.uuid4().hex[:8]
    alice_name = f"exa{seed}"
    bob_name = f"exb{seed}"
    carol_name = f"exc{seed}"

    alice_tok, alice_id = register(alice_name)
    bob_tok, bob_id = register(bob_name)
    carol_tok, carol_id = register(carol_name)

    # ---------- friends ----------
    print("\n== friends ==")
    st, r = http("POST", f"/users/{bob_id}/friend-request", {}, alice_tok)
    check("send friend request", st == 200 and r.get("success"))

    st, r = http("GET", "/users/me/friend-requests", None, bob_tok)
    incoming = r.get("incoming", [])
    check("bob sees incoming request from alice",
          any(i["user_id"] == alice_id for i in incoming))

    st, r = http("POST", f"/users/{alice_id}/friend-request/accept", {}, bob_tok)
    check("accept friend request", st == 200 and r.get("success"))

    st, r = http("GET", "/users/me/friends", None, alice_tok)
    check("alice friend list contains bob",
          any(u["id"] == bob_id for u in r.get("friends", [])))

    st, r = http("GET", "/users/me/notifications", None, alice_tok)
    check("alice got friend_accept notification",
          any(n["type"] == "friend_accept" for n in r.get("notifications", [])))

    st, r = http("GET", "/users/me/notifications", None, bob_tok)
    n = next((n for n in r.get("notifications", []) if n["type"] == "friend_request"), None)
    check("bob got friend_request notification with data",
          n is not None and alice_id in (n.get("data") or ""))

    # ---------- block ----------
    print("\n== block / unblock ==")
    st, r = http("POST", f"/users/{bob_id}/block", {}, alice_tok)
    check("block user", st == 200)
    st, r = http("GET", "/users/me/blocked", None, alice_tok)
    check("blocked list contains bob", any(u["id"] == bob_id for u in r.get("users", [])))
    st, r = http("DELETE", f"/users/{bob_id}/block", None, alice_tok)
    check("unblock user", st == 200)
    st, r = http("GET", "/users/me/blocked", None, alice_tok)
    check("blocked list is empty again", not any(u["id"] == bob_id for u in r.get("users", [])))

    # ---------- attachment upload ----------
    print("\n== attachments ==")
    st, r = http_multipart("/uploads/attachment", alice_tok, "file", "shot.png", PNG_BYTES)
    attach = r if st == 200 else {}
    check("upload attachment returns url + metadata",
          st == 200 and attach.get("url", "").startswith("/uploads/")
          and attach.get("filename") == "shot.png" and attach.get("size") == len(PNG_BYTES))
    st, raw = http_get_raw(_origin + attach.get("url", "/uploads/missing"))
    check("attachment is served statically", st == 200 and raw == PNG_BYTES)

    # ---------- server + members + mods ----------
    print("\n== moderators ==")
    st, srv = http("POST", "/servers", {"name": f"Extras {seed}"}, alice_tok)
    assert "id" in srv, f"server create failed: {srv}"
    sid, invite = srv["id"], srv["invite_code"]
    http("POST", "/servers/join", {"invite_code": invite}, bob_tok)
    http("POST", "/servers/join", {"invite_code": invite}, carol_tok)

    st, r = http("GET", f"/servers/{sid}/members", None, alice_tok)
    check("members list has roles",
          sorted(m["role"] for m in r.get("members", [])) == ["member", "member", "owner"])

    st, r = http("POST", f"/servers/{sid}/mods/{carol_id}", {}, alice_tok)
    check("owner promotes carol", st == 200)
    st, r = http("GET", f"/servers/{sid}/members", None, bob_tok)
    carol_row = next((m for m in r.get("members", []) if m["id"] == carol_id), {})
    check("carol shows as admin", carol_row.get("role") == "admin")

    st, r = http("GET", "/users/me/notifications", None, carol_tok)
    check("carol notified about mod role",
          any(n["type"] == "mod" for n in r.get("notifications", [])))

    st, r = http("DELETE", f"/servers/{sid}/members/{alice_id}", None, carol_tok)
    check("mod cannot kick the owner", st == 400)

    st, r = http("DELETE", f"/servers/{sid}/members/{bob_id}", None, carol_tok)
    check("moderator can kick a member", st == 200)

    http("POST", "/servers/join", {"invite_code": invite}, bob_tok)
    st, r = http("POST", f"/servers/{sid}/ban/{bob_id}", {}, carol_tok)
    check("moderator can ban a member", st == 200)
    st, r = http("POST", "/servers/join", {"invite_code": invite}, bob_tok)
    check("banned user cannot rejoin", st == 403)
    st, r = http("DELETE", f"/servers/{sid}/ban/{bob_id}", None, carol_tok)
    check("moderator can unban", st == 200)
    st, r = http("POST", "/servers/join", {"invite_code": invite}, bob_tok)
    check("unbanned user can rejoin", st == 200)

    st, r = http("DELETE", f"/servers/{sid}/mods/{carol_id}", None, alice_tok)
    check("owner demotes carol", st == 200)
    st, r = http("DELETE", f"/servers/{sid}/members/{bob_id}", None, carol_tok)
    check("demoted carol cannot kick", st == 403)
    st, r = http("DELETE", f"/servers/{sid}/members/{alice_id}", None, bob_tok)
    check("plain member cannot kick", st == 403)

    # ---------- server icon ----------
    st, r = http_multipart(f"/servers/{sid}/icon", alice_tok, "icon", "srv.png", PNG_BYTES)
    check("owner uploads server icon",
          st == 200 and "/uploads/server_" in r.get("icon_url", ""))
    st, r = http_multipart(f"/servers/{sid}/icon", bob_tok, "icon", "srv.png", PNG_BYTES)
    check("non-owner cannot change server icon", st == 403)

    # ---------- WS: attachment message + search + DM receipts ----------
    print("\n== ws: attachments, search, read receipts ==")
    st, chans = http("GET", f"/servers/{sid}/channels", None, alice_tok)
    chan_id = chans["channels"][0]["id"]
    marker = f"extrasmark{seed}"

    alice_ws_uri = f"{WS_BASE}?token={alice_tok}"
    async with websockets.connect(alice_ws_uri, open_timeout=10) as aws:
        await ws_recv_until(aws, lambda d: True, timeout=3)
        rid = await ws_send(aws, 407, {
            "channel_id": chan_id, "content": f"picture {marker}",
            "attachment": attach,
        })
        ok = await ws_recv_until(aws, lambda d: d.get("type") == 407 and d.get("request_id") == rid)
        check("channel send with attachment succeeds (ws 407)", ok is not None and ok["payload"].get("success"))
        msg_id = ok["payload"].get("message_id") if ok else ""

        st, r = http("GET", f"/channels/{chan_id}/messages?limit=10", None, alice_tok)
        msg = next((m for m in r.get("messages", []) if m["id"] == msg_id), None)
        check("history includes attachment metadata",
              msg is not None and msg.get("attachments")
              and msg["attachments"][0]["filename"] == "shot.png")

        # Global search finds the channel message
        rid = await ws_send(aws, 509, {"query": marker})
        rep = await ws_recv_until(aws, lambda d: d.get("type") == 509 and d.get("request_id") == rid)
        found = rep["payload"].get("messages", []) if rep else []
        check("global search finds channel message",
              any(m["id"] == msg_id for m in found))

        # Channel-scoped search matches too; a nonsense query returns nothing
        rid = await ws_send(aws, 509, {"query": marker, "channel_id": chan_id})
        rep = await ws_recv_until(aws, lambda d: d.get("type") == 509 and d.get("request_id") == rid)
        check("channel search finds the message",
              rep is not None and any(m["id"] == msg_id for m in rep["payload"].get("messages", [])))
        rid = await ws_send(aws, 509, {"query": f"zznotfound{seed}"})
        rep = await ws_recv_until(aws, lambda d: d.get("type") == 509 and d.get("request_id") == rid)
        check("search with no match returns empty", rep is not None and rep["payload"].get("messages") == [])

        # DM read receipt
        st, dm = http("POST", "/dms", {"user_id": bob_id}, alice_tok)
        dm_id = dm["id"]
        st, msg = http("POST", f"/dms/{dm_id}/messages", {"content": f"dm {marker}"}, alice_tok)
        st, r = http("POST", f"/dms/{dm_id}/read", {"message_id": msg["id"]}, bob_tok)
        check("bob marks dm read", st == 200 and r.get("read_at"))
        ev = await ws_recv_until(aws, lambda d: d.get("type") == 607)
        check("alice receives DM_READ event (ws 607)",
              ev is not None and ev["payload"].get("dm_id") == dm_id
              and ev["payload"].get("user_id") == bob_id)
        st, r = http("GET", f"/dms/{dm_id}/messages", None, alice_tok)
        reads = r.get("reads", [])
        check("dm history carries read receipts",
              any(x["user_id"] == bob_id and x.get("read_at") for x in reads))

    print(f"\n==== {PASS} passed, {FAIL} failed ====")
    return FAIL


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
