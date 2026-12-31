"""End-to-end test for the 2FA (TOTP) flow.

Runs against BASE (default: the isolated test server on port 8100).
Covers: setup -> enable -> login challenge -> code login -> backup code -> disable.
"""
import json
import os
import sys
import urllib.request
import uuid

import pyotp

BASE = os.environ.get("CHATAPP_TEST_BASE", "http://localhost:8100/api/v1")

PASS = 0
FAIL = 0


def check(name, cond):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  [OK] {name}")
    else:
        FAIL += 1
        print(f"  [FAIL] {name}")


def http(method, path, body=None, token=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, method=method)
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


def main():
    suffix = uuid.uuid4().hex[:6]
    username = f"twofa_{suffix}"

    print("== register + initial state ==")
    r = http("POST", "/auth/register", {"username": username, "email": f"{username}@test.com", "password": "password123"})
    check("register", "access_token" in r)
    token = r.get("access_token", "")

    r = http("GET", "/users/me/2fa", token=token)
    check("2FA initially disabled", r.get("enabled") is False)

    print("== setup ==")
    r = http("POST", "/users/me/2fa/setup", token=token)
    secret = r.get("secret", "")
    check("setup returns secret", len(secret) >= 16)
    check("setup returns otpauth uri", r.get("otpauth_uri", "").startswith("otpauth://totp/"))
    check("setup returns QR png", len(r.get("qr_png_base64", "")) > 100)

    totp = pyotp.TOTP(secret)

    print("== enable with bad code ==")
    r = http("POST", "/users/me/2fa/enable", {"code": "000000"}, token=token)
    check("bad code rejected", "Invalid code" in r.get("detail", ""))

    print("== enable with real code ==")
    r = http("POST", "/users/me/2fa/enable", {"code": totp.now()}, token=token)
    check("enable succeeds", r.get("success") is True)
    backup_codes = r.get("backup_codes", [])
    check("8 backup codes returned", len(backup_codes) == 8)

    print("== login now requires 2FA ==")
    r = http("POST", "/auth/login", {"username": username, "password": "password123"})
    check("login returns 2FA challenge", r.get("requires_2fa") is True and bool(r.get("temp_token")))
    check("no access token yet", "access_token" not in r)
    temp = r.get("temp_token", "")

    r = http("POST", "/auth/login/2fa", {"temp_token": temp, "code": "999999"})
    check("wrong TOTP rejected", "Invalid code" in r.get("detail", ""))

    r = http("POST", "/auth/login/2fa", {"temp_token": temp, "code": totp.now()})
    check("correct TOTP logs in", "access_token" in r)
    token2 = r.get("access_token", "")
    check("login returns user object", r.get("user", {}).get("username") == username)

    print("== backup code login ==")
    r = http("POST", "/auth/login", {"username": username, "password": "password123"})
    temp2 = r.get("temp_token", "")
    r = http("POST", "/auth/login/2fa", {"temp_token": temp2, "code": backup_codes[0]})
    check("backup code logs in", "access_token" in r)

    r = http("POST", "/auth/login", {"username": username, "password": "password123"})
    temp2b = r.get("temp_token", "")
    r = http("POST", "/auth/login/2fa", {"temp_token": temp2b, "code": backup_codes[1].replace("-", "").upper()})
    check("backup code without dash (uppercase) logs in", "access_token" in r)

    r = http("POST", "/auth/login", {"username": username, "password": "password123"})
    temp3 = r.get("temp_token", "")
    r = http("POST", "/auth/login/2fa", {"temp_token": temp3, "code": backup_codes[0]})
    check("used backup code is consumed", "Invalid code" in r.get("detail", ""))

    print("== disable ==")
    r = http("POST", "/users/me/2fa/disable", {"code": "000000"}, token=token2)
    check("wrong code cannot disable", "Invalid" in r.get("detail", ""))

    r = http("POST", "/users/me/2fa/disable", {"code": totp.now()}, token=token2)
    check("disable succeeds", r.get("success") is True)

    r = http("POST", "/auth/login", {"username": username, "password": "password123"})
    check("login without 2FA after disable", "access_token" in r)

    r = http("GET", "/users/me/2fa", token=token2)
    check("status reports disabled", r.get("enabled") is False)

    print()
    print(f"RESULT: {PASS} passed, {FAIL} failed")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
