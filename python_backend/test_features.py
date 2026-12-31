"""Feature tests for the 2026-10-16 batch:
kick/ban, avatars, @mentions, invites (ban-aware join), remember-me devices,
the 20-minute 2FA window, locked chats, cleared chats and account deactivation.

Run with the backend up:
    python test_features.py
Respects CHATAPP_TEST_BASE like test_backend.py.
"""
import asyncio
import json
import os
import sys
import urllib.error
import urllib.request
import uuid

import pyotp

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
    """Returns (status_code, parsed_body)."""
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


def http_upload(path: str, token: str, filename="pic.png",
                data=b"\x89PNG\r\n\x1a\n" + b"fakeimage" * 20):
    boundary = "----ChatAppTest" + uuid.uuid4().hex
    body = b""
    body += f"--{boundary}\r\n".encode()
    body += f'Content-Disposition: form-data; name="avatar"; filename="{filename}"\r\n'.encode()
    body += b"Content-Type: image/png\r\n\r\n"
    body += data + b"\r\n"
    body += f"--{boundary}--\r\n".encode()
    req = urllib.request.Request(BASE + path, data=body, method="POST")
    req.add_header("Content-Type", f"multipart/form-data; boundary={boundary}")
    req.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status, json.loads(resp.read().decode() or "{}")
    except urllib.error.HTTPError as e:
        return e.code, {}


def register(name: str) -> tuple[str, str]:
    """Returns (token, user_id) for a fresh account."""
    status, r = http("POST", "/auth/register", {
        "username": name, "email": f"{name}@test.com", "password": "password123",
    })
    assert "access_token" in r, f"register failed for {name}: {r}"
    return r["access_token"], r["user"]["id"]


async def ws_send(ws, mtype: int, payload: dict, request_id: str = ""):
    msg = {"type": mtype, "request_id": request_id or uuid.uuid4().hex, "timestamp": "", "payload": payload}
    await ws.send(json.dumps(msg))


async def ws_recv_until(ws, predicate, timeout=5.0):
    try:
        while True:
            raw = await asyncio.wait_for(ws.recv(), timeout=timeout)
            data = json.loads(raw)
            if predicate(data):
                return data
    except asyncio.TimeoutError:
        return None


async def main():
    suffix = uuid.uuid4().hex[:6]
    alice = f"alicet_{suffix}"
    bob = f"bobt_{suffix}"
    carol = f"carolt_{suffix}"

    # ---------------------------------------------------------------- avatars
    print("== Avatars ==")
    token_a, id_a = register(alice)
    status, r = http_upload("/users/me/avatar", token_a)
    check("avatar upload 200", status == 200 and r.get("avatar_url", "").startswith("/uploads/avatar_"))
    avatar_url = r.get("avatar_url", "")
    # the file is served
    served_ok = False
    try:
        with urllib.request.urlopen(_origin + avatar_url, timeout=10) as resp:
            served_ok = resp.status == 200
    except Exception as exc:
        print("    avatar fetch failed:", exc)
    check("avatar file served", served_ok)
    status, r = http("GET", "/users/me", token=token_a)
    check("avatar_url on profile", r.get("avatar_url") == avatar_url)

    # -------------------------------------------------------------- kick/ban
    print("== Kick / ban / invites ==")
    token_b, id_b = register(bob)
    _, r = http("POST", "/servers", {"name": "BanTest Server"}, token=token_a)
    server_id, invite = r["id"], r["invite_code"]
    _, r = http("GET", f"/servers/{server_id}/channels", token=token_a)
    channel_id = r["channels"][0]["id"]

    status, r = http("POST", "/servers/join", {"invite_code": invite}, token=token_b)
    check("bob joins with invite", status == 200)
    _, r = http("POST", "/servers/join", {"invite_code": invite}, token=token_b)
    check("join is idempotent", r.get("success") is True or r.get("id") == server_id)

    status, r = http("DELETE", f"/servers/{server_id}/members/{id_a}", token=token_b)
    check("non-owner cannot kick", status == 403)
    status, r = http("DELETE", f"/servers/{server_id}/members/{id_a}", token=token_a)
    check("owner cannot kick himself", status == 400)

    status, r = http("DELETE", f"/servers/{server_id}/members/{id_b}", token=token_a)
    check("kick succeeds", status == 200)
    _, r = http("GET", "/servers", token=token_b)
    check("kicked bob loses the server", all(s["id"] != server_id for s in r.get("servers", [])))
    status, r = http("POST", "/servers/join", {"invite_code": invite}, token=token_b)
    check("kicked user can rejoin", status == 200)

    status, r = http("POST", f"/servers/{server_id}/ban/{id_b}", token=token_b)
    check("non-owner cannot ban", status == 403)
    status, r = http("POST", f"/servers/{server_id}/ban/{id_b}", token=token_a)
    check("ban succeeds", status == 200)
    status, r = http("POST", "/servers/join", {"invite_code": invite}, token=token_b)
    check("banned user cannot rejoin", status == 403 and "banned" in str(r.get("detail", "")).lower())
    status, r = http("GET", f"/servers/{server_id}/bans", token=token_a)
    check("ban list shows bob", any(b.get("user_id") == id_b for b in r.get("bans", [])))
    status, r = http("GET", f"/servers/{server_id}/bans", token=token_b)
    check("non-owner cannot view bans", status == 403)
    status, r = http("DELETE", f"/servers/{server_id}/ban/{id_b}", token=token_a)
    check("unban succeeds", status == 200)
    status, r = http("POST", "/servers/join", {"invite_code": invite}, token=token_b)
    check("unbanned user can rejoin", status == 200)

    # -------------------------------------------------------------- mentions
    print("== @mentions ==")
    import websockets
    async with websockets.connect(f"{WS_BASE}?token={token_a}") as ws_a, \
               websockets.connect(f"{WS_BASE}?token={token_b}") as ws_b:
        await asyncio.sleep(0.3)

        rid = uuid.uuid4().hex
        await ws_send(ws_a, 407, {
            "channel_id": channel_id, "content": f"hey @{bob} look at this", "reply_to": "",
        }, rid)
        evt = await ws_recv_until(ws_a, lambda d: d.get("type") == 500 and "look at this" in d.get("payload", {}).get("content", ""))
        check("message carries mentions list", evt is not None and bob in evt["payload"].get("mentions", []))
        resp = await ws_recv_until(ws_a, lambda d: d.get("request_id") == rid)
        check("mention message ack", resp is not None and resp["payload"].get("success") is True)

        evt = await ws_recv_until(ws_b, lambda d: d.get("type") == 900 and d.get("payload", {}).get("kind") == "mention")
        check("bob gets mention notification", evt is not None)
        check("notification names alice", evt is not None and evt["payload"].get("from_username") == alice)
        check("notification links channel", evt is not None and evt["payload"].get("channel_id") == channel_id)

        # DM mention
        _, r = http("POST", "/dms", {"user_id": id_b}, token=token_a)
        dm_id = r.get("id", "")
        rid = uuid.uuid4().hex
        await ws_send(ws_a, 604, {"dm_id": dm_id, "content": f"@{bob} dm ping", "reply_to": ""}, rid)
        evt = await ws_recv_until(ws_b, lambda d: d.get("type") == 900 and d.get("payload", {}).get("dm_id") == dm_id)
        check("bob gets DM mention notification", evt is not None)

    status, r = http("GET", "/users/me/notifications", token=token_b)
    check("notifications stored via REST", any(n.get("type") == "mention" for n in r.get("notifications", [])))
    status, r = http("POST", "/users/me/notifications/read", token=token_b)
    check("mark read succeeds", status == 200)
    status, r = http("GET", "/users/me/notifications?unread_only=true", token=token_b)
    check("unread list is empty after read", r.get("notifications") == [])

    # ------------------------------------------- 2FA user: remember + window
    print("== Remember-me devices + 2FA window (TOTP user) ==")
    token_c, id_c = register(carol)
    status, r = http("POST", "/users/me/2fa/setup", token=token_c)
    secret = r.get("secret", "")
    check("totp setup returns secret", bool(secret))
    status, r = http("POST", "/users/me/2fa/enable", {"code": pyotp.TOTP(secret).now()}, token=token_c)
    check("totp enable", r.get("success") is True)

    status, r = http("POST", "/auth/login", {"username": carol, "password": "password123"})
    check("login now asks for 2FA", r.get("requires_2fa") is True)
    temp_token = r.get("temp_token", "")
    status, r = http("POST", "/auth/login/2fa", {
        "temp_token": temp_token, "code": pyotp.TOTP(secret).now(), "remember": True,
    })
    check("2fa login with remember", "access_token" in r and "trusted_token" in r)
    token_c2 = r.get("access_token", "")
    trusted = r.get("trusted_token", "")

    status, r = http("GET", "/users/me/2fa", token=token_c2)
    check("fresh 2FA login opens sudo window", r.get("sudo_active") is True)

    status, r = http("POST", "/auth/login", {"username": carol, "password": "password123", "trusted_token": trusted})
    check("trusted device skips 2FA", "access_token" in r and not r.get("requires_2fa"))
    status, r = http("POST", "/auth/login", {"username": carol, "password": "password123", "trusted_token": "bogus"})
    check("wrong device token still asks 2FA", r.get("requires_2fa") is True)

    # ---------------------------------------- locked chats + 20-minute window
    print("== Locked chats + 20-minute window ==")
    # carol: lock a channel, read immediately — window is open, no re-ask
    _, r = http("POST", "/servers", {"name": "LockTest"}, token=token_c)
    server_c, invite_c = r["id"], r["invite_code"]
    _, r = http("GET", f"/servers/{server_c}/channels", token=token_c)
    channel_c = r["channels"][0]["id"]
    chat_key = f"ch:{channel_c}"
    status, r = http("POST", "/users/me/locks", {"chat_key": chat_key, "locked": True}, token=token_c)
    check("lock chat succeeds", r.get("success") is True)
    status, r = http("GET", f"/users/me/locks", token=token_c)
    check("lock list shows key", chat_key in r.get("locked", []))
    status, r = http("GET", f"/channels/{channel_c}/messages", token=token_c)
    check("open window lets carol read locked chat", status == 200)

    # bob (no 2FA): locked chat demands confirmation, password path
    _, r = http("POST", "/auth/login", {"username": bob, "password": "password123"})
    token_b2 = r.get("access_token", "")
    http("POST", "/servers/join", {"invite_code": invite_c}, token=token_b2)
    status, r = http("POST", "/users/me/locks", {"chat_key": chat_key, "locked": True}, token=token_b2)
    check("bob locks the chat", r.get("success") is True)
    status, r = http("GET", f"/channels/{channel_c}/messages", token=token_b2)
    check("locked chat demands 2FA (428)", status == 428)
    status, r = http("POST", "/auth/sudo/start", token=token_b2)
    check("sudo/start says password for no-2FA user", r.get("method") == "password")
    status, r = http("POST", "/auth/sudo/verify", {"code": "wrong"}, token=token_b2)
    check("wrong password rejected", status == 401)
    status, r = http("POST", "/auth/sudo/verify", {"code": "password123"}, token=token_b2)
    check("password opens window", r.get("success") is True and bool(r.get("sudo_until")))
    status, r = http("GET", f"/channels/{channel_c}/messages", token=token_b2)
    check("locked chat readable inside window", status == 200)

    # unlock requires confirmation too
    status, r = http("POST", "/users/me/locks", {"chat_key": chat_key, "locked": False}, token=token_c)
    check("unlock uses carol's open window", r.get("success") is True)

    # ------------------------------------------------------------- clear chat
    print("== Clear chat ==")
    async with websockets.connect(f"{WS_BASE}?token={token_b2}") as ws_b2:
        await asyncio.sleep(0.3)
        rid = uuid.uuid4().hex
        await ws_send(ws_b2, 407, {"channel_id": channel_c, "content": "history keeps piling up", "reply_to": ""}, rid)
        await ws_recv_until(ws_b2, lambda d: d.get("request_id") == rid)
    status, r = http("GET", f"/channels/{channel_c}/messages", token=token_b2)
    check("bob sees history before clear", len(r.get("messages", [])) > 0)
    status, r = http("POST", f"/channels/{channel_c}/clear", token=token_b2)
    check("clear uses the still-open window (no re-ask)", status == 200)
    status, r = http("GET", f"/channels/{channel_c}/messages", token=token_b2)
    check("bob's history empty after clear", r.get("messages") == [])
    status, r = http("GET", f"/channels/{channel_c}/messages", token=token_c)
    check("carol still sees the messages", len(r.get("messages", [])) > 0)

    # ------------------------------------------------------------ deactivate
    print("== Deactivate account ==")
    status, r = http("POST", "/users/me/deactivate", token=token_b2)
    check("deactivate uses the same window", status == 200)
    status, r = http("POST", "/auth/login", {"username": bob, "password": "password123"})
    check("deactivated account cannot log in", status == 403 and "deactivated" in str(r.get("detail", "")).lower())
    status, r = http("GET", "/users/me", token=token_b2)
    check("old token rejected (403)", status == 403)

    # a brand-new user must confirm before deactivating
    dave = f"davet_{suffix}"
    token_d, _ = register(dave)
    status, r = http("POST", "/users/me/deactivate", token=token_d)
    check("fresh user gets 428 for deactivate", status == 428)
    status, r = http("POST", "/auth/sudo/start", token=token_c)
    check("carol sudo/start knows TOTP", r.get("method") in ("totp", "open"))

    # --------------------------------------------------------- reaction del
    print("== Reaction add + remove ==")
    http("POST", "/servers/join", {"invite_code": invite}, token=token_c)
    async with websockets.connect(f"{WS_BASE}?token={token_a}") as ws_a, \
               websockets.connect(f"{WS_BASE}?token={token_c}") as ws_c:
        await asyncio.sleep(0.3)
        rid = uuid.uuid4().hex
        await ws_send(ws_a, 407, {"channel_id": channel_id, "content": "react to me", "reply_to": ""}, rid)
        resp = await ws_recv_until(ws_a, lambda d: d.get("request_id") == rid)
        check("message for reactions sent", resp is not None)

        evt = await ws_recv_until(ws_c, lambda d: d.get("type") == 500 and d.get("payload", {}).get("content") == "react to me")
        msg_id = evt["payload"]["id"] if evt else ""

        rid = uuid.uuid4().hex
        await ws_send(ws_c, 505, {"message_id": msg_id, "emoji": "🎉"}, rid)
        resp = await ws_recv_until(ws_c, lambda d: d.get("request_id") == rid)
        check("reaction add ack", resp is not None and resp["payload"].get("success") is True)
        evt = await ws_recv_until(ws_a, lambda d: d.get("type") == 505 and d.get("payload", {}).get("message_id") == msg_id)
        check("alice sees reaction add", evt is not None and evt["payload"]["reaction"]["count"] == 1)

        rid = uuid.uuid4().hex
        await ws_send(ws_c, 506, {"message_id": msg_id, "emoji": "🎉"}, rid)
        resp = await ws_recv_until(ws_c, lambda d: d.get("request_id") == rid)
        check("reaction remove ack", resp is not None and resp["payload"].get("success") is True)
        evt = await ws_recv_until(ws_a, lambda d: d.get("type") == 506 and d.get("payload", {}).get("message_id") == msg_id)
        check("alice sees reaction removed", evt is not None)
        check("count is zero after remove", evt is not None and evt["payload"].get("reaction", {}).get("count") == 0)

        status, r = http("GET", f"/channels/{channel_id}/messages?limit=5", token=token_a)
        target = next((m for m in r.get("messages", []) if m["id"] == msg_id), None)
        check("history shows no reactions after remove", target is not None and all(not g.get("user_ids") for g in target.get("reactions", [])))

    print(f"\n{PASS} passed, {FAIL} failed")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
