"""Verify the shared public room: startup backfill + fresh registration."""
import json
import time
import urllib.request
import uuid

from app.database import engine

BASE = "http://127.0.0.1:8000"

# Wait for the server to come up
for _ in range(80):
    try:
        with urllib.request.urlopen(BASE + "/health", timeout=2) as r:
            if r.status == 200:
                break
    except Exception:
        time.sleep(0.5)
else:
    raise SystemExit("FAIL: server did not come up")


def call(method, path, token=None, body=None):
    req = urllib.request.Request(BASE + path, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", "Bearer " + token)
    data = json.dumps(body).encode() if body is not None else None
    with urllib.request.urlopen(req, data=data) as r:
        return json.loads(r.read().decode())


name = "roomtest" + uuid.uuid4().hex[:6]
reg = call("POST", "/api/v1/auth/register", body={
    "username": name,
    "email": name + "@example.com",
    "password": "Passw0rd!23",
})
token = reg["access_token"]
print(f"registered fresh user: {name}")

servers = call("GET", "/api/v1/servers", token=token)["servers"]
print("fresh user's servers:", [(s["name"], s["id"]) for s in servers])
pub = [s for s in servers if s["name"] == "ChatApp"]
if not pub:
    raise SystemExit("FAIL: fresh user did NOT land in the ChatApp room!")
pub_id = pub[0]["id"]

chans = call("GET", f"/api/v1/servers/{pub_id}/channels", token=token)["channels"]
print("public room channels:", [(c["name"], c["type"]) for c in chans])
if not any(c["name"] == "general" for c in chans):
    raise SystemExit("FAIL: no #general channel in the public room!")

# Existing accounts backfilled?
with engine.connect() as conn:
    total = conn.exec_driver_sql("SELECT COUNT(*) FROM users").scalar()
    members = conn.exec_driver_sql(
        "SELECT user_id FROM server_members WHERE server_id = ?", (pub_id,)
    ).fetchall()
    member_ids = {row[0] for row in members}
    missing = conn.exec_driver_sql(
        "SELECT id, username FROM users WHERE id NOT IN (SELECT user_id FROM server_members WHERE server_id = ?)",
        (pub_id,),
    ).fetchall()

print(f"users={total}  public_members={len(member_ids)}")
if missing:
    print("NOT backfilled:", missing)
    raise SystemExit("FAIL: some existing users are not in the public room")

net_fix = conn.exec_driver_sql("SELECT id FROM users WHERE username = 'net_fix'").fetchone()
if net_fix:
    print("net_fix in public room:", net_fix[0] in member_ids)

print("ALL CHECKS PASSED")
