"""Quick check: WS ServerCreate -> ChannelList -> MessageSend (the + button flow)."""
import asyncio, json, sys, urllib.request, uuid
import websockets

BASE = "http://localhost:8000/api/v1"


def http(method, path, body=None, token=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.loads(r.read().decode() or "{}")


async def wait_for(ws, request_id, timeout=5.0):
    try:
        while True:
            d = json.loads(await asyncio.wait_for(ws.recv(), timeout))
            if d.get("request_id") == request_id:
                return d
    except asyncio.TimeoutError:
        return None


async def main():
    u = "wstest_" + uuid.uuid4().hex[:6]
    r = http("POST", "/auth/register", {"username": u, "email": u + "@t.com", "password": "password123"})
    tok = r["access_token"]

    ok = True
    async with websockets.connect(f"ws://localhost:8000/ws?token={tok}") as ws:
        # 1) ServerCreate over WS (what the + button does)
        rid = uuid.uuid4().hex
        await ws.send(json.dumps({"type": 301, "request_id": rid, "payload": {"name": "WS Test Server"}}))
        resp = await wait_for(ws, rid)
        if resp and resp.get("type") == 301 and resp["payload"].get("id"):
            sid = resp["payload"]["id"]
            print(f"  [OK] WS ServerCreate -> id={sid}")
        else:
            print(f"  [FAIL] WS ServerCreate: {resp}")
            return 1

        # 2) ChannelList over WS (what selecting a server triggers)
        rid = uuid.uuid4().hex
        await ws.send(json.dumps({"type": 400, "request_id": rid, "payload": {"server_id": sid}}))
        resp = await wait_for(ws, rid)
        chans = resp["payload"].get("channels", []) if resp else []
        if any(c["name"] == "general" for c in chans):
            cid = next(c["id"] for c in chans if c["name"] == "general")
            print(f"  [OK] WS ChannelList -> #general id={cid}")
        else:
            print(f"  [FAIL] WS ChannelList: {resp}")
            return 1

        # 3) MessageSend over WS (what Enter does) — collect ack AND broadcast
        rid = uuid.uuid4().hex
        await ws.send(json.dumps({"type": 407, "request_id": rid, "payload": {"channel_id": cid, "content": "hello from ws test"}}))
        seen_ack = seen_broadcast = False
        try:
            while not (seen_ack and seen_broadcast):
                d = json.loads(await asyncio.wait_for(ws.recv(), 5))
                if d.get("request_id") == rid:
                    seen_ack = d["payload"].get("success") is True
                if d.get("type") == 500 and d["payload"].get("content") == "hello from ws test":
                    seen_broadcast = True
        except asyncio.TimeoutError:
            pass

        if seen_ack:
            print("  [OK] WS MessageSend ack")
        else:
            print("  [FAIL] WS MessageSend ack")
            return 1
        if seen_broadcast:
            print("  [OK] MessageNew broadcast received (renders in chat)")
        else:
            print("  [FAIL] No MessageNew broadcast")
            return 1

    print("WS FLOW: ALL OK")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
