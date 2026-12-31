# ChatApp Local Windows Deployment Guide

**Current status: LOCAL-READY is NO-GO.** The live local backend cannot start safely
until the owner provisions `CHATAPP_SECRET` and explicitly approves migration of the
legacy schema v0 database. See [LOCAL_DEPLOYMENT_STATUS.md](LOCAL_DEPLOYMENT_STATUS.md).

This guide explains the secure local Windows deployment path. It does not authorize
modifying `python_backend/chat.db`, rotating credentials, migrating the database, or
building/distributing a production EXE/installer.

## 1. Safety rules

- Original accounts, messages, uploads, E2EE data, and `.env` must be preserved.
- Never print `.env`, secrets, tokens, or database rows in logs or support output.
- Never place `CHATAPP_SECRET`, SMTP passwords, or other secrets in command-line
  arguments, source files, `run.bat`, screenshots, or documentation.
- Do not disable authentication, 2FA/E2EE, secret checks, or database schema checks.
- Never run `tunnels\start_tunnel.bat`, cloudflared, or another public tunnel for a
  secure local deployment.
- Only `127.0.0.1:8000` is exposed by default. LAN/network exposure requires an
  explicit opt-in configuration described below.

## 2. Prerequisites

- Windows with the project at `C:\Users\User\ChatApp`.
- The existing Python virtual environment at
  `C:\Users\User\ChatApp\python_backend\venv` (or create one with Python 3.11+ from
  `requirements.txt`).
- A modern browser with IndexedDB and WASM support for E2EE direct messages.
- Enough free disk space for isolated test/rehearsal databases; do not store
  rehearsal copies in public or shared folders.
- Node.js only if you run the JavaScript checks in `python_backend\tests`.

## 3. Python environment setup

`python_backend\run.bat` creates `venv` if missing and installs `requirements.txt`.
For a manual, offline-friendly setup (when dependencies are already installed or
available from an approved package source):

```bat
cd /d C:\Users\User\ChatApp\python_backend
python -m venv venv
venv\Scripts\python.exe -m pip install -r requirements.txt
```

Do not pass secrets on any command line. The application loads private values from
`python_backend\.env` or the process/service environment.

## 4. Configuration requirements

Configuration is loaded by `python_backend\app\config.py` through
`python_backend\app\env_loader.py`.

- **Precedence:** existing OS/service environment variables override values in the
  env file. `CHATAPP_ENV_FILE` can point to an explicit env file for a separate
  profile; the default is `python_backend\.env`.
- **Safe parsing:** the loader never executes shell code, never expands variables,
  never logs file contents, and reports only a file/line for malformed env-file lines.
- **Required secret:** `CHATAPP_SECRET` is mandatory, must be at least 32 random
  characters, and weak/default/placeholder values are rejected.
- **SMTP validation:** if any SMTP variable is supplied, host, user, and password must
  be set together. Ports, security mode (`starttls` or `ssl`), control characters,
  and placeholders are validated; SMTP failure messages never print credential
  values. When all SMTP variables are absent, email delivery is disabled. Current
  `python_backend\.env` contains private SMTP settings; never display that file.
- **Do not set `CHATAPP_SHOW_2FA_CODES` on a real deployment.** It is test-only.
- **Bind settings:**

  | Setting | Safe default | Notes |
  |---|---|---|
  | `CHATAPP_HOST` | `127.0.0.1` | Loopback only. `localhost` is normalized to `127.0.0.1`. Invalid values fail closed. |
  | `CHATAPP_PORT` | `8000` | Integer from 1 to 65535; invalid values fail closed. |

  Setting `CHATAPP_HOST=0.0.0.0` (or a specific LAN IP) is an explicit network-exposure
  choice. `run.bat` does **not** start the LAN proxy or any public tunnel
  automatically. The existing LAN helper `tunnels\start_lan_proxy.bat` remains
  available for manual, explicitly approved LAN developer use only.

- **Local vs future production:** use `python_backend\.env` for the local development
  profile and a separate `CHATAPP_ENV_FILE` or OS/service environment for future
  production. Do not copy local secrets into production configuration.

## 5. Secure secret provisioning (owner action)

The read-only deployment gate did **not** generate or change `CHATAPP_SECRET`.
Provisioning must be done deliberately by the owner.

1. **Choose the approved secret.** Use the existing approved secret for an existing
   deployment, or create a new strong random value (at least 32 characters) only if
   the owner approves a new/rotated secret. Do not use placeholders or examples.
   Keep it in an approved password manager; never paste it into chat, logs, URLs, or
   shell command arguments.
2. **Add it privately.** Open `C:\Users\User\ChatApp\python_backend\.env` in a private
   editor (for example, Notepad on the local machine) and add the line:

   ```dotenv
   CHATAPP_SECRET=<owner-approved-strong-secret>
   ```

   Preserve existing SMTP keys and do not print or share the file. For a future
   production/service profile, set `CHATAPP_SECRET` in the OS/service environment or
   a separate private env file instead of reusing the local `.env`.
3. **Restrict file permissions** (owner-only plus SYSTEM):

   ```powershell
   powershell -NoProfile -ExecutionPolicy Bypass -File C:\Users\User\ChatApp\scripts\protect_secret.ps1 -Path C:\Users\User\ChatApp\python_backend\.env
   ```

   Verify with `icacls C:\Users\User\ChatApp\python_backend\.env`: only the current
   user and `SYSTEM` should have access, with inheritance disabled. Never commit the
   file; root `.gitignore` excludes it.
4. **Validate without printing values:**

   ```bat
   cd /d C:\Users\User\ChatApp\python_backend
   venv\Scripts\python.exe -c "from app import config; config.validate_runtime_config(); print('CONFIG_OK')"
   ```

   This validates configuration only. It does not migrate the database or start a
   server. Expected result once fixed: `CONFIG_OK` and nothing secret printed.
5. **Do not rotate an existing secret casually.** Rotating invalidates existing
   sessions/tokens and must follow the owner's approved incident/recovery process.

SMTP credentials in the existing `.env` have not been rotated by this work. The owner
must rotate the exposed SMTP app password and verify mail delivery separately before
any production use; update `.env` privately and reapply the ACL afterwards.

## 6. Local startup instructions

**Only start locally after both blocking items are resolved** (strong secret
provisioned and the owner-approved database migration/maintenance window completed;
see the status report and `PRODUCTION_READINESS_PLAN.md`).

```bat
cd /d C:\Users\User\ChatApp\python_backend
run.bat
```

`run.bat` now:

1. Uses/creates the local virtual environment and installs requirements.
2. Applies the owner-only ACL to `.env` when present and refuses to start if that
   fails.
3. Runs `python -m app.launcher`, which validates configuration, verifies the SQLite
   schema read-only (a brand-new empty database may be initialized; an existing
   outdated database is never migrated and fails closed), acquires a per-port local
   single-instance lock, prints sanitized status, and starts Uvicorn on the configured
   host/port.
4. Does not start LAN proxy, router forwarding, or any public tunnel.

On success the launcher prints the browser and health URLs and the server binds
`127.0.0.1:8000` by default. If startup is blocked, it exits nonzero with a sanitized
message; raw tracebacks and secret values are not printed by the launcher.

Manual equivalent after dependencies exist:

```bat
cd /d C:\Users\User\ChatApp\python_backend
venv\Scripts\python.exe -m app.launcher
```

## 7. Local shutdown instructions

1. In the same console window, press `Ctrl+C`.
2. Wait for the graceful shutdown messages, including `Shutting down`,
   `Application shutdown complete`, and `Finished server process`.
3. The console should return to the prompt; the launcher exits cleanly with code 0.
4. Verify the port is no longer listening:

   ```powershell
   Get-NetTCPConnection -LocalPort 8000 -State Listen -ErrorAction SilentlyContinue
   ```

   No output means the backend is stopped. Check the owning process before stopping
   anything manually; do not kill unrelated Python processes. Starting `run.bat` or
   the launcher a second time on the same port is refused with an "already running"
   message by the single-instance lock.

## 8. Verify the backend is running

- Browser URL: `http://127.0.0.1:8000/web/`
- Health check:

  ```powershell
  Invoke-RestMethod http://127.0.0.1:8000/api/v1/health
  ```

  Expected JSON: `{"status":"ok","service":"ChatApp","version":"1.0.0"}`.

- Confirm loopback-only binding:

  ```powershell
  Get-NetTCPConnection -LocalPort 8000 -State Listen
  ```

  The local address must be `127.0.0.1`, not `0.0.0.0` or a LAN address, unless
  network exposure was explicitly configured and approved.

- API explorer: `/docs` is disabled (404) unless a strong explicit docs password is
  configured; do not enable it for ordinary local use.
- Do not use a public tunnel for local verification.

## 9. Browser and E2EE behavior

- The web client uses relative same-origin API paths (`/api/v1`) and derives the
  WebSocket target from `location.host` (`ws://`/`wss://`), so it connects to the
  same local backend origin that served it.
- WebSocket authentication uses a short-lived single-use ticket sent as the
  `Sec-WebSocket-Protocol: chatapp.v1.<ticket>` subprotocol. Tickets and JWTs are
  not placed in URLs.
- Remembered-device listing uses the `X-ChatApp-Device-Token` header; authentication
  tokens must not appear in query strings. The web client uses `Authorization:
  Bearer` for REST authentication and sends the refresh token in a JSON request body.
- E2EE initialization loads pinned vendor JS/WASM assets, verifies their SHA-256
  pins, and stores the device vault encrypted in IndexedDB. E2EE remains required;
  group DMs are disabled in this build. Do not disable or alter this protocol.
- Logout revokes the server session when possible and clears local access/refresh
  tokens, closes the WebSocket, clears E2EE runtime state, and returns to login.
  Browser refresh restores the authenticated session from existing local storage and
  reloads E2EE state/history.
- Existing limitation: the current web client stores its own access/refresh tokens
  in browser `localStorage` (pre-existing design). Do not introduce additional
  insecure storage; a future production audit should consider a more XSS-resistant
  storage/credential design.
- Web assets in `index.html` have matching SRI integrity pins; if an asset changes,
  update its SRI pin and cache-busting query in the same change.

## 10. Database backup and migration warnings

- Live database: `C:\Users\User\ChatApp\python_backend\chat.db` (schema v0,
  unversioned). **Back it up and do not modify, delete, reset, or migrate it without
  explicit owner approval and a maintenance window.**
- Startup never migrates an existing database. If the schema is outdated, it aborts
  read-only with a message pointing to the explicit `app.db_migrate` workflow.
- Before any approved migration: stop every ChatApp writer, take a verified encrypted
  backup using the documented tooling (`backup_chatapp.py` and
  `PRODUCTION_READINESS_PLAN.md`), rehearse the procedure on disposable copies with
  the production-key policy, and keep the original snapshot untouched.
- Do not use `apply_plan.py`. Only use the documented `python -m app.db_migrate`
  dry-run/apply/restore procedure after explicit approval. A second read-only dry run
  after migration should report schema version 2 and `has_changes: false`.
- Complete any migration of a copy only as a disposable test; never point test servers
  or test credentials at the live database. Do not store plaintext database copies or
  secrets in shared/public locations.

## 11. Troubleshooting

| Symptom | Cause / safe action |
|---|---|
| `startup blocked: CHATAPP_SECRET must be set...` | Owner must provision an approved strong `CHATAPP_SECRET` privately and apply the ACL. Do not weaken validation or generate a secret automatically. |
| `CHATAPP_SECRET is too weak...` / placeholder error | Replace with a strong non-placeholder value; never echo it or put it in command arguments. |
| `SMTP configuration is partial` or placeholder error | Fix the named `CHATAPP_SMTP_*` variables together; never print values. Leave all SMTP variables unset if email delivery is intentionally disabled. |
| `Database schema is outdated or unversioned; startup aborted without modifying it.` | Expected for the current v0 live database. Do not bypass or auto-migrate. Follow the approved backup/dry-run/migration procedure in `PRODUCTION_READINESS_PLAN.md`; keep startup blocked until then. |
| `already running on port 8000` | Another launcher is active. Stop it gracefully with `Ctrl+C` in its console or identify the owning process; do not start duplicate processes. |
| Bind/port error (`address already in use`, etc.) | Stop the conflicting service or choose an explicit `CHATAPP_PORT`; check firewall/antivirus. Do not open router port forwarding or a tunnel. |
| Browser fails to load after asset change | Check the browser console for an SRI mismatch; ensure `index.html` integrity matches `web/app.js` and cache-bust version was updated, then hard-refresh. Clear only ChatApp site data/service worker if needed; do not clear unrelated browser data. |
| E2EE unavailable / vault locked | Use a modern browser with IndexedDB/WASM; reload to unlock the vault. Do not disable E2EE or edit encrypted vault contents. |
| Experimenting with LAN access | Explicitly configure `CHATAPP_HOST=0.0.0.0` (or LAN IP) and, if needed, run `tunnels\start_lan_proxy.bat` manually; apply firewall and TLS controls for the environment. Never expose publicly or use public tunnel scripts. |

## 12. Related documents

- [LOCAL_DEPLOYMENT_STATUS.md](LOCAL_DEPLOYMENT_STATUS.md) — current verification
  status, test results, blockers, and NO-GO decision.
- [PRODUCTION_READINESS_PLAN.md](PRODUCTION_READINESS_PLAN.md) — migration, backup,
  secret, and production runbooks.
- [RELEASE_GATE_REPORT.md](RELEASE_GATE_REPORT.md) — prior read-only release-gate
  evidence.
- [E2EE_SECURITY.md](E2EE_SECURITY.md) — E2EE design, limitations, and audit scope.
- [WINDOWS_DISTRIBUTION_PLAN.md](WINDOWS_DISTRIBUTION_PLAN.md) — future signed Windows
  packaging gates (development EXEs are not production releases).
