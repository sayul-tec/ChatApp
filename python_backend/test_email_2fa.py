"""End-to-end test for email-code 2FA.

Runs against BASE (default: the isolated test server on port 8100).
Start that test server with CHATAPP_SHOW_2FA_CODES=1 so the API exposes the
generated code (dev_code) to the suite. Real servers keep this off, so normal
clients never receive a 2FA code.
"""
import json
import os
import sys
import urllib.request
import uuid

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


def wrong_code(real: str) -> str:
    """A 6-digit code that is not the real one."""
    return "111111" if real == "000000" else "000000"


def main():
    suffix = uuid.uuid4().hex[:6]
    username = f"email2fa_{suffix}"

    print("== register + initial state ==")
    r = http("POST", "/auth/register", {"username": username, "email": f"{username}@test.com", "password": "password123"})
    check("register", "access_token" in r)
    token = r.get("access_token", "")

    r = http("GET", "/users/me/2fa", token=token)
    check("2FA initially disabled", r.get("enabled") is False and r.get("method") == "")

    print("== start (sends a code) ==")
    r = http("POST", "/users/me/2fa/email/start", token=token)
    check("start returns sent=true", r.get("sent") is True)
    check("masked email looks right", "***@" in r.get("masked_email", ""))
    if not r.get("dev_code"):
        print("  [SKIP] this server has real email configured (no dev_code in the reply).")
        print("         Run this suite against a dev-mode server (no CHATAPP_SMTP_*) to walk the full flow.")
        return 0
    check("dev mode reports the code (no SMTP configured)", r.get("dev_mode") is True and len(r.get("dev_code", "")) == 6)
    dev_code = r.get("dev_code", "")

    print("== resend cooldown ==")
    r = http("POST", "/users/me/2fa/email/start", token=token)
    check("immediate resend is rate-limited", "wait" in r.get("detail", "").lower())

    print("== verify ==")
    r = http("POST", "/users/me/2fa/email/verify", {"code": wrong_code(dev_code)}, token=token)
    check("wrong code rejected", "detail" in r)

    r = http("POST", "/users/me/2fa/email/verify", {"code": dev_code}, token=token)
    check("correct code enables email 2FA", r.get("success") is True)

    r = http("GET", "/users/me/2fa", token=token)
    check("status reports email method", r.get("enabled") is True and r.get("method") == "email")

    print("== login now asks for an emailed code ==")
    r = http("POST", "/auth/login", {"username": username, "password": "password123"})
    check("login returns email challenge", r.get("requires_2fa") is True and r.get("method") == "email")
    check("challenge includes temp token", bool(r.get("temp_token")))
    check("challenge includes masked email", "***@" in r.get("masked_email", ""))
    check("dev mode returns the code for local testing", len(r.get("dev_code", "")) == 6)
    check("no access token yet", "access_token" not in r)
    temp = r.get("temp_token", "")
    login_code = r.get("dev_code", "")

    r = http("POST", "/auth/login/email/verify", {"temp_token": temp, "code": wrong_code(login_code)})
    check("wrong login code rejected", "detail" in r)

    r = http("POST", "/auth/login/email/verify", {"temp_token": temp, "code": login_code})
    check("correct login code returns tokens", "access_token" in r and "refresh_token" in r)
    check("login returns user payload", r.get("user", {}).get("username") == username)

    print("== disable ==")
    token2 = r.get("access_token", "")
    r = http("POST", "/users/me/2fa/email/disable", token=token2)
    check("disable succeeds", r.get("success") is True)

    r = http("GET", "/users/me/2fa", token=token2)
    check("2FA disabled again", r.get("enabled") is False and r.get("method") == "")

    r = http("POST", "/auth/login", {"username": username, "password": "password123"})
    check("login without code after disable", "access_token" in r)

    print(f"\n{PASS} passed, {FAIL} failed")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
