"""End-to-end smoke test for the ChatApp backend.

Registers two users, creates a server, sends messages over WebSocket using the
single-use ticket subprotocol, tests reactions/edits/deletes, verifies that
legacy plaintext DMs are rejected, and checks REST endpoints.  Encrypted DM
delivery is covered by the real-browser E2EE suites.

Run only against an isolated temporary server/database, never the live one.
"""
import asyncio
import json
import os
import sys
import urllib.request
import uuid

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


def http(method: str, path: str, body: dict | None = None, token: str | None = None) -> dict:
    url = BASE + path
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return json.loads(resp.read().decode() or "{}")
    except urllib.error.HTTPError as e:
        try:
            return json.loads(e.read().decode())
        except Exception:
            return {"detail": str(e)}


async def ws_send(ws, mtype: int, payload: dict, request_id: str = "") -> None:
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
    user_a = f"alice_{suffix}"
    user_b = f"bob_{suffix}"

    print("== REST: register/login ==")
    r = http("POST", "/auth/register", {"username": user_a, "email": f"{user_a}@test.com", "password": "password123"})
    check("register alice", "access_token" in r)
    token_a = r.get("access_token", "")
    id_a = r.get("user", {}).get("id", "")

    r = http("POST", "/auth/register", {"username": user_b, "email": f"{user_b}@test.com", "password": "password123"})
    check("register bob", "access_token" in r)
    token_b = r.get("access_token", "")
    id_b = r.get("user", {}).get("id", "")

    r = http("POST", "/auth/login", {"username": user_a, "password": "password123"})
    check("login alice", "access_token" in r)

    r = http("POST", "/auth/login", {"username": user_a, "password": "wrong"})
    check("login rejects wrong password", r.get("detail") == "Invalid username or password")

    print("== REST: create server + channel ==")
    r = http("POST", "/servers", {"name": "Test Server"}, token=token_a)
    check("create server", r.get("name") == "Test Server")
    server_id = r.get("id", "")
    invite = r.get("invite_code", "")

    r = http("GET", f"/servers/{server_id}/channels", token=token_a)
    check("default channel exists", len(r.get("channels", [])) == 1)
    channel_id = r["channels"][0]["id"] if r.get("channels") else ""

    http("POST", "/servers/join", {"invite_code": invite}, token=token_b)
    r = http("GET", "/servers", token=token_b)
    check("bob sees joined server", any(s["id"] == server_id for s in r.get("servers", [])))

    print("== WebSocket: ticket connect + heartbeat ==")
    import websockets
    ticket_a = http("POST", "/auth/ws-ticket", None, token=token_a).get("ticket", "")
    ticket_b = http("POST", "/auth/ws-ticket", None, token=token_b).get("ticket", "")
    check("ws tickets issued", bool(ticket_a) and bool(ticket_b))
    async with websockets.connect(
        WS_BASE, subprotocols=[f"chatapp.v1.{ticket_a}"]
    ) as ws_a, websockets.connect(
        WS_BASE, subprotocols=[f"chatapp.v1.{ticket_b}"]
    ) as ws_b:

        # Drain presence events
        await asyncio.sleep(0.3)

        rid = uuid.uuid4().hex
        await ws_send(ws_a, 103, {}, rid)
        resp = await ws_recv_until(ws_a, lambda d: d.get("request_id") == rid)
        check("heartbeat ack", resp is not None and resp.get("type") == 104)

        print("== WebSocket: send message ==")
        rid = uuid.uuid4().hex
        await ws_send(ws_a, 407, {"channel_id": channel_id, "content": "Hello from Alice!", "reply_to": ""}, rid)
        resp = await ws_recv_until(ws_a, lambda d: d.get("request_id") == rid)
        check("send message ack", resp is not None and resp.get("payload", {}).get("success") is True)

        evt = await ws_recv_until(ws_b, lambda d: d.get("type") == 500 and d.get("payload", {}).get("content") == "Hello from Alice!")
        check("bob receives MessageNew broadcast", evt is not None)
        msg_id = evt["payload"]["id"] if evt else ""

        print("== WebSocket: reactions ==")
        rid = uuid.uuid4().hex
        await ws_send(ws_b, 505, {"message_id": msg_id, "emoji": "\U0001F44D"}, rid)
        resp = await ws_recv_until(ws_b, lambda d: d.get("request_id") == rid)
        check("reaction ack", resp is not None and resp.get("payload", {}).get("success") is True)

        evt = await ws_recv_until(ws_a, lambda d: d.get("type") == 505 and d.get("payload", {}).get("message_id") == msg_id)
        check("alice sees ReactionAdd with count", evt is not None and evt["payload"]["reaction"]["count"] == 1)
        check("reaction group has bob id", evt is not None and id_b in evt["payload"]["reaction"]["user_ids"])

        print("== WebSocket: edit + delete ==")
        rid = uuid.uuid4().hex
        await ws_send(ws_a, 408, {"message_id": msg_id, "content": "Edited content"}, rid)
        resp = await ws_recv_until(ws_a, lambda d: d.get("request_id") == rid)
        check("edit ack", resp is not None and resp.get("payload", {}).get("success") is True)

        evt = await ws_recv_until(ws_b, lambda d: d.get("type") == 501 and d.get("payload", {}).get("id") == msg_id)
        check("bob sees MessageUpdate", evt is not None and evt["payload"]["content"] == "Edited content")

        rid = uuid.uuid4().hex
        await ws_send(ws_a, 409, {"message_id": msg_id}, rid)
        resp = await ws_recv_until(ws_a, lambda d: d.get("request_id") == rid)
        check("delete ack", resp is not None and resp.get("payload", {}).get("success") is True)

        evt = await ws_recv_until(ws_b, lambda d: d.get("type") == 502 and d.get("payload", {}).get("message_id") == msg_id)
        check("bob sees MessageDelete", evt is not None)

        print("== WebSocket: typing indicator ==")
        await ws_send(ws_a, 410, {"channel_id": channel_id})
        evt = await ws_recv_until(ws_b, lambda d: d.get("type") == 410)
        check("typing event received", evt is not None and evt["payload"].get("username") == user_a)

        print("== WebSocket: DM legacy-plaintext rejection ==")
        rid = uuid.uuid4().hex
        await ws_send(ws_a, 601, {"user_id": id_b}, rid)
        resp = await ws_recv_until(ws_a, lambda d: d.get("request_id") == rid)
        check("DM create ack", resp is not None and "id" in resp.get("payload", {}))
        dm_id = resp["payload"]["id"] if resp else ""

        rid = uuid.uuid4().hex
        await ws_send(ws_a, 604, {"dm_id": dm_id, "content": "Hey Bob, plaintext DM!"}, rid)
        resp = await ws_recv_until(ws_a, lambda d: d.get("request_id") == rid)
        check(
            "plaintext DM rejected with E2EE error",
            resp is not None
            and resp.get("type") == 999
            and resp.get("payload", {}).get("code") == "E2EE_REQUIRED",
        )

        print("== WebSocket: user search ==")
        rid = uuid.uuid4().hex
        await ws_send(ws_b, 702, {"query": user_a}, rid)
        resp = await ws_recv_until(ws_b, lambda d: d.get("request_id") == rid)
        check("user search finds alice", resp is not None and any(u["id"] == id_a for u in resp["payload"]["users"]))

    print("== REST: messages history ==")
    r = http("GET", f"/channels/{channel_id}/messages?limit=50", token=token_b)
    check("message history endpoint", "messages" in r)

    r = http("GET", f"/dms", token=token_b)
    check("dm list for bob", any(d["id"] == dm_id for d in r.get("dms", [])))

    print("== REST: friends ==")
    r = http("POST", f"/users/{id_b}/friend-request", token=token_a)
    check("alice sends friend request", r.get("success") is True)
    r = http("POST", f"/users/{id_a}/friend-request/accept", token=token_b)
    check("bob accepts friend request", r.get("success") is True)
    r = http("GET", "/users/me/friends", token=token_a)
    check("alice sees bob as friend", any(u["id"] == id_b for u in r.get("friends", [])))

    print("== Auth guard ==")
    r = http("GET", "/users/me", token="invalid-token")
    check("invalid token rejected", "Not authenticated" in r.get("detail", "") or "Invalid" in r.get("detail", ""))

    print()
    print(f"RESULT: {PASS} passed, {FAIL} failed")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
