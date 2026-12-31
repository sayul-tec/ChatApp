"""Tests for the round-4 batch (2026-10-17):

- multi-invite system: create with expiry / use limits, list, revoke, join rules
- remembered devices ("remember me"): names, list, revoke, revoke-all
- account deactivation: hidden from search, trusted devices cleared,
  reactivation via email code
- backwards compatibility: body-less invite POST keeps older clients working

Run with the backend up:
    python test_round4.py
Respects CHATAPP_TEST_BASE like the other suites.

Note: the reactivation flow proves identity with an email code. Start the test
backend with CHATAPP_SHOW_2FA_CODES=1 so the suite can read the generated code
from the response. Real servers leave that flag off, so codes are emailed (or
printed only to the server console) and never returned to clients.
"""
import json
import os
import sqlite3
import urllib.error
import urllib.request
import uuid

import pyotp

BASE = os.environ.get("CHATAPP_TEST_BASE", "http://localhost:8000/api/v1")
DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "chat.db")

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
        with urllib.request.urlopen(req, timeout=15) as resp:
            return resp.status, json.loads(resp.read().decode() or "{}")
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read().decode())
        except Exception:
            return e.code, {"detail": str(e)}


def db_exec(sql: str, params: tuple = ()):
    con = sqlite3.connect(DB_PATH, timeout=10)
    try:
        con.execute(sql, params)
        con.commit()
    finally:
        con.close()


def db_scalar(sql: str, params: tuple = ()):
    con = sqlite3.connect(DB_PATH, timeout=10)
    try:
        row = con.execute(sql, params).fetchone()
        return row[0] if row else None
    finally:
        con.close()


def clear_otp_cooldown(username: str):
    """Tests fire many code requests in a row; skip the 30s resend cooldown."""
    db_exec("UPDATE users SET otp_sent_at=NULL WHERE username=?", (username,))


def register(name: str) -> tuple[str, str]:
    status, r = http("POST", "/auth/register", {
        "username": name, "email": f"{name}@test.com", "password": "password123",
    })
    assert "access_token" in r, f"register failed for {name}: {r}"
    return r["access_token"], r["user"]["id"]


def main():
    seed = uuid.uuid4().hex[:8]
    alice_name = f"ina{seed}"
    bob_name = f"inb{seed}"
    carol_name = f"inc{seed}"
    dave_name = f"ind{seed}"
    erin_name = f"ine{seed}"

    alice_tok, alice_id = register(alice_name)
    bob_tok, bob_id = register(bob_name)
    carol_tok, carol_id = register(carol_name)
    dave_tok, dave_id = register(dave_name)
    erin_tok, erin_id = register(erin_name)

    print("\n== invites: create / list ==")
    s, server = http("POST", "/servers", {"name": f"srv{seed}"}, alice_tok)
    server_id = server["id"]
    legacy = server["invite_code"]

    s, r = http("GET", f"/servers/{server_id}/invites", token=alice_tok)
    invites = r.get("invites", [])
    check("list shows the permanent code first",
          s == 200 and invites and invites[0]["code"] == legacy and invites[0]["permanent"])

    s, inv = http("POST", f"/servers/{server_id}/invites",
                  {"max_uses": 2, "max_age_minutes": 60}, alice_tok)
    check("create invite with limit + expiry",
          s == 200 and len(inv.get("code", "")) == 8 and inv["max_uses"] == 2
          and inv["permanent"] is False and inv.get("invite_code") == inv.get("code"))
    code2 = inv["code"]

    s, r = http("GET", f"/servers/{server_id}/invites", token=alice_tok)
    row2 = next((i for i in r["invites"] if i["code"] == code2), None)
    check("list shows creator + uses + expiry fields",
          row2 is not None and row2["created_by_username"] == alice_name
          and row2["uses"] == 0 and row2["expires_at"] and not row2["expired"])

    print("\n== invites: joining ==")
    s, _ = http("POST", "/servers/join", {"invite_code": code2}, bob_tok)
    check("bob joins with the limited invite", s == 200)
    s, r = http("GET", f"/servers/{server_id}/invites", token=alice_tok)
    check("use counted after join",
          next(i for i in r["invites"] if i["code"] == code2)["uses"] == 1)

    http("POST", "/servers/join", {"invite_code": code2}, bob_tok)
    s, r = http("GET", f"/servers/{server_id}/invites", token=alice_tok)
    check("re-joining does not burn another use",
          next(i for i in r["invites"] if i["code"] == code2)["uses"] == 1)

    s, _ = http("POST", "/servers/join", {"invite_code": code2}, carol_tok)
    check("carol joins (limit reached exactly)", s == 200)
    s, r = http("POST", "/servers/join", {"invite_code": code2}, dave_tok)
    check("used-up invite is rejected", s == 410)
    s, r = http("GET", f"/servers/{server_id}/invites", token=alice_tok)
    check("used_up flag set",
          next(i for i in r["invites"] if i["code"] == code2)["used_up"] is True)

    s, _ = http("POST", "/servers/join", {"invite_code": legacy}, dave_tok)
    check("legacy permanent code still joins", s == 200)

    s, inv2 = http("POST", f"/servers/{server_id}/invites", {"max_age_minutes": 30}, alice_tok)
    db_exec("UPDATE server_invites SET expires_at='2020-01-01 00:00:00' WHERE code=?", (inv2["code"],))
    s, r = http("POST", "/servers/join", {"invite_code": inv2["code"]}, erin_tok)
    check("expired invite is rejected", s == 410)

    print("\n== invites: revoking ==")
    s, inv3 = http("POST", f"/servers/{server_id}/invites", {}, alice_tok)
    s, _ = http("DELETE", f"/servers/{server_id}/invites/{inv3['code']}", None, alice_tok)
    check("creator revokes own invite", s == 200)
    s, _ = http("POST", "/servers/join", {"invite_code": inv3["code"]}, erin_tok)
    check("revoked invite no longer joins", s == 404)

    s, _ = http("DELETE", f"/servers/{server_id}/invites/{legacy}", None, alice_tok)
    check("permanent code cannot be revoked", s == 400)

    s, bobinv = http("POST", f"/servers/{server_id}/invites", {"max_uses": 0}, bob_tok)
    check("plain member can create an invite", s == 200)
    s, _ = http("DELETE", f"/servers/{server_id}/invites/{bobinv['code']}", None, carol_tok)
    check("another member cannot revoke it", s == 403)
    s, _ = http("DELETE", f"/servers/{server_id}/invites/{bobinv['code']}", None, alice_tok)
    check("owner can revoke anyone's invite", s == 200)

    s, r = http("POST", f"/servers/{server_id}/invites", None, alice_tok)
    check("body-less invite POST (older client) still works",
          s == 200 and r.get("invite_code") == r.get("code"))

    s, _ = http("GET", f"/servers/{server_id}/invites", token=erin_tok)
    check("non-member cannot list invites", s == 403)

    print("\n== remembered devices ==")
    dana_name = f"indv{seed}"
    devname = "DEV-PC (Windows)"
    dana_tok, dana_id = register(dana_name)
    s, r = http("POST", "/users/me/2fa/setup", None, dana_tok)
    secret = r.get("secret", "")
    check("TOTP setup returns a secret", bool(secret))
    s, r = http("POST", "/users/me/2fa/enable", {"code": pyotp.TOTP(secret).now()}, dana_tok)
    check("TOTP enabled", r.get("success") is True)

    s, r = http("POST", "/auth/login", {"username": dana_name, "password": "password123"})
    check("login asks for the app code", s == 200 and r.get("requires_2fa") and r.get("method") == "totp")
    s, r = http("POST", "/auth/login/2fa", {
        "temp_token": r["temp_token"], "code": pyotp.TOTP(secret).now(),
        "remember": True, "device_name": devname,
    })
    check("remembered login returns a device token", s == 200 and bool(r.get("trusted_token")))
    tok1 = r.get("trusted_token", "")

    s, r = http("GET", f"/auth/devices?current_token={tok1}", token=dana_tok)
    devs = r.get("devices", [])
    check("device listed with its name and 'current' flag",
          s == 200 and len(devs) == 1 and devs[0]["name"] == devname and devs[0]["is_current"] is True)
    dev1_id = devs[0]["id"]

    s, r = http("POST", "/auth/login", {"username": dana_name, "password": "password123",
                                        "trusted_token": tok1})
    check("trusted device skips 2FA", s == 200 and not r.get("requires_2fa") and r.get("access_token"))

    clear_otp_cooldown(dana_name)
    s, r = http("POST", "/auth/login", {"username": dana_name, "password": "password123"})
    s, r = http("POST", "/auth/login/2fa", {
        "temp_token": r["temp_token"], "code": pyotp.TOTP(secret).now(),
        "remember": True, "device_name": "Phone",
    })
    tok2 = r.get("trusted_token", "")
    s, r = http("GET", "/auth/devices", token=dana_tok)
    check("two remembered devices, none marked current without the token",
          len(r.get("devices", [])) == 2 and not any(d["is_current"] for d in r["devices"]))

    s, _ = http("DELETE", f"/auth/devices/{dev1_id}", None, dana_tok)
    check("revoke a device", s == 200)
    s, r = http("POST", "/auth/login", {"username": dana_name, "password": "password123",
                                        "trusted_token": tok1})
    check("revoked device must use 2FA again", r.get("requires_2fa") is True)

    s, r = http("POST", "/auth/devices/revoke-all", {"keep_current": True, "current_token": tok2}, dana_tok)
    check("revoke-all with keep_current spares this device", s == 200 and r.get("revoked") == 0)
    s, r = http("GET", f"/auth/devices?current_token={tok2}", token=dana_tok)
    check("kept device still listed as current",
          len(r.get("devices", [])) == 1 and r["devices"][0]["is_current"] is True)

    s, r = http("POST", "/auth/devices/revoke-all", {"keep_current": False}, dana_tok)
    check("revoke-all clears everything", s == 200 and r.get("revoked") == 1)
    clear_otp_cooldown(dana_name)
    s, r = http("POST", "/auth/login", {"username": dana_name, "password": "password123",
                                        "trusted_token": tok2})
    check("forgotten device must use 2FA again", r.get("requires_2fa") is True)

    s, r = http("DELETE", f"/auth/devices/{dev1_id}", None, bob_tok)
    check("cannot revoke someone else's device", s == 404)

    print("\n== deactivation: hidden from search, devices cleared ==")
    s, r = http("POST", "/auth/sudo/start", None, dana_tok)
    check("sudo sees the window still open from the 2FA login",
          s == 200 and r.get("method") in ("open", "totp"))
    s, r = http("POST", "/auth/sudo/verify", {"code": pyotp.TOTP(secret).now()}, dana_tok)
    check("sudo window opened", s == 200 and r.get("success"))
    s, r = http("POST", "/users/me/deactivate", None, dana_tok)
    check("account deactivated", s == 200)

    check("deactivation cleared remembered devices",
          db_scalar("SELECT COUNT(*) FROM trusted_devices WHERE user_id=?", (dana_id,)) == 0)

    s, r = http("POST", "/auth/login", {"username": dana_name, "password": "password123",
                                        "trusted_token": tok2})
    check("deactivated account cannot log in even with a device token", s == 403)

    s, r = http("POST", "/auth/reactivate/start", {"username": dana_name, "password": "wrongpw"})
    check("reactivate refuses wrong password", s == 401)

    s, r = http("POST", "/auth/reactivate/start", {"username": dana_name, "password": "password123"})
    check("reactivate start asks for the app code", s == 200 and r.get("method") == "totp")

    s, r = http("POST", "/auth/reactivate/verify",
                {"username": dana_name, "password": "password123", "code": "000000"})
    check("reactivate rejects a wrong code", s == 401)
    s, r = http("POST", "/auth/reactivate/verify",
                {"username": dana_name, "password": "password123", "code": pyotp.TOTP(secret).now()})
    check("reactivate succeeds with the right code", s == 200 and r.get("success"))

    s, r = http("POST", "/auth/login", {"username": dana_name, "password": "password123"})
    check("reactivated account can log in again (2FA still on)",
          s == 200 and r.get("requires_2fa") is True)

    s, r = http("POST", "/auth/reactivate/start", {"username": dana_name, "password": "password123"})
    check("reactivate refuses an active account", s == 400)

    print("\n== deactivation without 2FA: search + reactivation ==")
    ghost_name = f"ing{seed}"
    ghost_tok, ghost_id = register(ghost_name)
    s, r = http("GET", f"/users/search?q={ghost_name}", token=alice_tok)
    check("active user appears in search",
          any(u["username"] == ghost_name for u in r.get("users", [])))

    s, r = http("POST", "/auth/sudo/start", None, ghost_tok)
    check("sudo falls back to the password", s == 200 and r.get("method") == "password")
    s, r = http("POST", "/auth/sudo/verify", {"code": "password123"}, ghost_tok)
    check("password confirms the sudo window", s == 200 and r.get("success"))
    s, r = http("POST", "/users/me/deactivate", None, ghost_tok)
    check("no-2FA account deactivates", s == 200)

    s, r = http("GET", f"/users/search?q={ghost_name}", token=alice_tok)
    check("deactivated user is hidden from search",
          not any(u["username"] == ghost_name for u in r.get("users", [])))

    s, r = http("POST", "/auth/reactivate/start", {"username": ghost_name, "password": "password123"})
    check("no-2FA reactivation also emails a code",
          s == 200 and r.get("method") == "email" and bool(r.get("dev_code")))
    s, r = http("POST", "/auth/reactivate/verify", {
        "username": ghost_name, "password": "password123", "code": r["dev_code"],
    })
    check("no-2FA reactivation succeeds", s == 200 and r.get("success"))
    s, r = http("POST", "/auth/login", {"username": ghost_name, "password": "password123"})
    check("no-2FA account logs straight in after reactivation",
          s == 200 and not r.get("requires_2fa") and r.get("access_token"))
    s, r = http("GET", f"/users/search?q={ghost_name}", token=alice_tok)
    check("reactivated user reappears in search",
          any(u["username"] == ghost_name for u in r.get("users", [])))

    print(f"\n===== {PASS} passed, {FAIL} failed =====")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
