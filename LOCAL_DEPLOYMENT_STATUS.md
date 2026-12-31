# ChatApp Local Deployment Status

**Decision: LOCAL-READY = NO-GO.** Do not mark local deployment approved yet.
The code/configuration path has been hardened and tested in isolation, but the live
local startup remains blocked by two required owner decisions: `CHATAPP_SECRET` is
missing, and the live database is still unversioned schema v0 (the application
requires v2 and fails closed without migrating).

The read-only verification pass that produced this status did not modify the live
database, `.env`, credentials, encryption data, or production configuration. It did
not generate/rotate any secret, apply any migration, or build/distribute a production
EXE.

## 1. Verified features

- **Configuration loading (`app/config.py`, `app/env_loader.py`):**
  - `CHATAPP_SECRET` is mandatory; missing, weak, known-default, and placeholder
    values fail closed with sanitized messages that name variables only.
  - SMTP settings are validated: partial configuration, invalid port/security,
    control characters, and placeholders fail closed; SMTP failure paths do not log
    or print secrets. All SMTP variables unset disables email according to existing
    application requirements.
  - OS/process environment variables take precedence over env-file values; an
    explicit `CHATAPP_ENV_FILE` must exist; the default local `.env` is optional.
  - `.env` ACL is restricted to `NT AUTHORITY\SYSTEM` and the current user
    (`DESKTOP-8IPKA14\User`), both FullControl, inheritance disabled. File hash and
    size were unchanged through the pass.
- **Safe local bind defaults:**
  - Default `HOST` = `127.0.0.1`, `PORT` = `8000` in `app/config.py`.
  - Explicit `CHATAPP_HOST`/`CHATAPP_PORT` overrides are validated; invalid values
    fail closed without echoing the value. Explicit LAN binding remains possible
    only by deliberate configuration.
  - `run.bat` no longer hardcodes `0.0.0.0:8000`, no longer advertises/starts a LAN
    proxy or public tunnel automatically, and delegates to the safe launcher.
  - Existing LAN helper files (`tunnels\lan_proxy.py`,
    `tunnels\start_lan_proxy.bat`, etc.) were left in place as explicit manual tools;
    they are not started by the local launcher.
- **Startup and shutdown (`app/launcher.py`, `run.bat`):**
  - Checks configuration before binding; validates database schema before binding;
    a new empty database is initialized by existing behavior, while an existing
    outdated/non-matching schema fails closed read-only and is never migrated.
  - Sanitized errors with no tracebacks or secret values for config/schema blockers;
    config validation is re-run at runtime.
  - Per-port Windows local named mutex prevents duplicate local instances; a second
    launcher on the same port exits 1 with a sanitized "already running" message.
  - Uvicorn graceful shutdown on `Ctrl+C`/termination signals was verified: logs
    `Shutting down`, `Application shutdown complete`, `Finished server process`;
    launcher exits with code 0. No duplicate process remains.
  - Log redaction is installed before server startup; synthetic test secret never
    appeared in launcher output, server log, or access log.
- **Web client connection (`web/app.js`, `web/index.html`):**
  - Relative same-origin API base `/api/v1`; WebSocket URL uses `location.host`
    with `ws:`/`wss:`; single-use WS ticket goes in the
    `chatapp.v1.<ticket>` subprotocol, never a URL query/JWT.
  - Remembered-device token now travels in the `X-ChatApp-Device-Token` header
    instead of `?current_token=`; token never appears in the device-list URL.
    Backend header/legacy behavior tests pass.
  - Auth state uses `Authorization: Bearer` for REST and refresh-token JSON body;
    refresh/retry and session-revocation handling verified by existing tests.
  - E2EE loads SHA-256-pinned JS/WASM assets, initializes the encrypted IndexedDB
    vault, remains required, and group DMs remain rejected/blocked.
  - Logout clears local access/refresh tokens, closes the WebSocket, clears E2EE
    runtime state, and returns to login (inspected in `web/app.js`; covered by
    browser E2EE UI exercise for login/E2EE state).
  - `index.html` SRI pins match current assets; `app.js` cache-bust version updated
    and pin recomputed/tested.
  - No new browser storage mechanism was introduced. Pre-existing access/refresh
    token storage in `localStorage` remains an existing limitation (documented in
    the guide, not newly added).

## 2. Local API, auth, E2EE, and security test results

All tests ran against isolated temporary databases/env files and synthetic values,
except the explicit read-only copy check and live metadata/hash checks described
below. Actual virtualenv path: `C:\Users\User\ChatApp\python_backend\venv`.

| Check | Result |
|---|---|
| `venv\Scripts\python.exe -m compileall -q app tests` | exit 0 |
| `venv\Scripts\python.exe -m pytest -q tests` | **71 passed**, 0 failed, 2 Passlib warnings, 129.27s (includes 6 new `test_local_deployment.py` tests) |
| `node tests\frontend_e2ee_logic_checks.mjs` | `FRONTEND_E2EE_LOGIC_OK`, exit 0 |
| `node --check web\app.js` | exit 0 |
| `node --check web\e2ee.js` | exit 0 |
| Browser `tests\browser_e2ee_e2e.py` against isolated launcher/temp DB/`127.0.0.1:8105` | `BROWSER_E2EE_E2E_OK`, exit 0 |
| Browser `tests\browser_e2ee_simultaneous.py` same isolated server | `SIMULTANEOUS_E2EE_OK`, exit 0 |
| Browser `tests\browser_security_ui.py` same isolated server | `BROWSER_SECURITY_UI_OK`, exit 0 |
| Browser server log scan | 0 `chatapp.v1.` subprotocol hits; 0 query-token hits; 0 synthetic secret hits |
| Isolated HTTP/WS smoke `test_backend.py` against launcher/temp DB/random port | `28 passed, 0 failed`; launcher health OK; graceful stop rc 0 |
| New `tests/test_local_deployment.py` | 6 passed (host defaults/overrides, invalid bind sanitized, web header token, missing secret sanitized, outdated DB fail-closed unchanged, duplicate/lifecycle/graceful shutdown) |
| Existing auth tests in suite | Registration, login/password verification, email verification, OTP/email 2FA, TOTP, secret-word confirmation, password recovery/reset, device/trusted-token/new-device verification, session revocation/logout, rate limits all covered and passed |
| Existing E2EE/security regression tests | Encrypted DM validation/no plaintext leak, tamper/replay, key rotation/revocation/directory signing, group DM rejection, WS auth/plaintext rejection, upload restrictions, path/traversal defenses, CSP/SRI, backup encryption, migration rollback all passed |
| Read-only live-config validation attempt | Launcher exit 2 with sanitized `startup blocked: CHATAPP_SECRET must be set...`; no traceback or secret values |

Browser suites ran with a fresh isolated launcher instance, temporary SQLite database,
temporary empty env file, synthetic secret, and seven fresh temporary Chrome profiles;
all temporary processes/profiles/server files were removed afterward. No live server
was started against the live database.

### Later isolated feature verification (2026-12-31)

The following feature work was verified only against temporary databases, temporary
env files, synthetic accounts and fresh Chrome profiles. It did **not** touch the live
database, live `.env`, uploads or credentials, and it does **not** change the NO-GO
decision or resolve the live blockers above.

- Backend suite: **90 passed, 2 warnings** (`venv\Scripts\python.exe -m pytest -q`),
  including ChatApp+ Vault, gift transfer/notification, gift validation,
  Plus-discount gifts, server-folder grouping/limits/colours/expiry/membership
  pruning, member cosmetics, and frontend hook tests.
- `node --check web\app.js` passed; SRI pins match `app.js?v=53` and
  `style.css?v=45`; service-worker cache is `chatapp-shell-v57`.
- Isolated headless-Chrome/CDP smoke tests passed:
  - Ownership-gated emoji tokens: an unowned typed
    `[[sticker:asticker-fire]]` displayed the locked `🔒 Sticker` placeholder
    (tooltip naming the Blazing Animated Pack) instead of raw token text while
    free static and animated tokens rendered; after buying the Blazing Animated
    Pack the placeholder rerendered as an animated fire emoji.
  - Server folders and new Plus perks: real DOM drag events created a folder,
    a third server was dragged into it, free accounts saw the locked colour
    panel, and ChatApp+ members could rename it, save preset `#ff5fa2`, save
    custom `#12ab34` and persist collapse state; member-list golden names,
    badge/accessory and profile-card Plus glow were verified, as was the owner's
    golden identity in chat.
  - Earlier Vault/gifting smoke remained green: seven Shop tabs, Vault activation
    and equipping, Animated picker insertion, theme gifting and discounted
    375-Coin ChatApp+ gifting with recipient state and notifications verified
    through the API.
- The live backend was not restarted during this verification; the running
  process may still serve earlier web assets until an owner-approved restart.

## 3. Database status

| Item | Result |
|---|---|
| Live path | `C:\Users\User\ChatApp\python_backend\chat.db` |
| Size / mtime | `4,968,448` bytes; `2026-12-27 20:42:41` |
| SHA-256 (beginning and end of pass) | `FE15AC7CAC24F867A25B4B88CA6BF4E0F1C6932D1C5BDAB09FB51EB3776BAEB3` |
| Integrity | `PRAGMA quick_check` = `ok` (on disposable read-only copy) |
| Schema | `user_version = 0`; 51 tables; `schema_migrations` absent; `auth_rate_limits` absent; journal mode `delete` |
| Live migration applied | **No** |
| Live writes/deletes/resets | **None** |
| Disposable copy | SHA-256 matched live baseline; read-only queries loaded account/user, message, auth-session/refresh-token, E2EE device/envelope models and auth lookup; no rows were printed |
| Read-only migration dry run on disposable copy | exit 0; `has_changes: true`, not applied; reports missing 1 table and 2 indexes |
| Launcher against disposable copy | exit 1; `Database schema is outdated or unversioned; startup aborted without modifying it`; copy hash unchanged |
| Application requirement | Schema version 2; startup fails closed on existing v0/unversioned database and never auto-migrates |

Model/query counts checked only as counts (no contents displayed): users 23, messages
1,051, auth_sessions 14, refresh_tokens 14, e2ee_devices 0, e2ee_envelopes 0.

The live database remains at the exact baseline. Because the application requires
schema v2, the live database is a hard blocker to local startup until an owner-approved
backup/dry-run/maintenance-window migration is completed and verified.

## 4. Missing configuration / failed or unverified checks

- **Missing:** `CHATAPP_SECRET` is absent from the live `python_backend\.env`
  (which currently contains only four SMTP keys); no secret was generated or written
  by this pass.
- **Not started live:** live backend startup cannot pass configuration validation;
  even with a secret, it would fail closed on schema v0. Therefore live local
  startup/browser smoke is **not approved**.
- **SMTP:** local `.env` was not modified and SMTP password was not rotated.
  Provider-side rotation/credential validity cannot be verified locally; owner action
  required. Live mail delivery was not tested (only isolated SMTP unit tests with
  monkeypatched transport passed).
- **Unverified in production-like conditions:** encrypted backup/decrypt/restore with
  the actual production backup key policy; migration-copy rehearsal with real-sized
  data and approved production-key handling; clean-VM install/upgrade/rollback/
  uninstall/firewall/shutdown; post-migration live smoke; native C++ GUI/network/TLS/
  DPAPI runtime tests (source-level tests passed; existing local dev EXEs were not
  rebuilt or tested as production artifacts).
- **Independent security audit:** not performed for E2EE/vodozemac WASM,
  protocol/supply chain, or browser storage model. Browser/unit tests passing is not a
  substitute for an independent cryptographic audit.
- **Packaging:** production EXE/installer/MSI/signing pipeline was not built or
  distributed; Windows distribution gates remain deferred per
  `WINDOWS_DISTRIBUTION_PLAN.md`.
- **Credential scan note:** exact SMTP credential values were searched in 235
  text/source/document/report/log files (excluding `.env` itself and binary database
  backups) — **0 hits**. Historical binary `chat.db.bak-*` files were excluded from
  that text scan and must not be treated as clean/redistributable; owner cleanup of
  historical copies remains required under the prior release-gate findings.

## 5. Security status

- Authentication, 2FA/OTP, recovery, device/session controls, and E2EE were not
  disabled or weakened.
- E2EE required remains enabled; group DMs remain disabled/rejected.
- `.env` ACL inherited disabled, only SYSTEM + current user FullControl; size 609,
  mtime `2026-12-29 18:12:58`, SHA-256
  `46DBF17E9C556162BB46E925970062928D06B732BAA82BC0785C7ED93006D830` unchanged.
- Launcher and docs/code contain no plaintext real credentials; test values were
  synthetic and temporary. No secret was passed via command-line arguments.
- No live database, upload, key, or configuration file was modified; no migration
  was run.

## 6. Remaining manual actions (in order)

1. **Owner: rotate exposed SMTP credentials and verify mail delivery.** Update
   `python_backend\.env` privately with the new provider-issued app password; do not
   print it; reapply the ACL with `scripts\protect_secret.ps1`; verify 2FA/password
   recovery delivery through the approved process. This pass did not rotate it.
2. **Owner: provision the approved strong `CHATAPP_SECRET`** in the private `.env`
   (or future service environment) using the exact steps in
   `LOCAL_DEPLOYMENT_GUIDE.md` section 5; apply ACL; run the config-only validation
   command. Do not weaken validation or use a placeholder. Keep the existing secret
   unchanged for an existing deployment unless a rotation is explicitly approved.
3. **Owner: approve a maintenance window and the live database migration.**
   Stop all writers; take/verify an encrypted backup per
   `PRODUCTION_READINESS_PLAN.md`; run the read-only dry run
   `venv\Scripts\python.exe -m app.db_migrate --db C:\Users\User\ChatApp\python_backend\chat.db --dry-run`;
   rehearse backup/restore/migration on disposable copies with the production-key
   policy; then explicitly apply `--apply --backup-dir <private-dir>` during the
   approved window. Never run `apply_plan.py`. Verify a second dry run reports schema
   version 2 with `has_changes: false`, then run the approved production/local smoke
   checks.
4. **Owner/auditor: complete the independent E2EE/vodozemac WASM and supply-chain
   audit** and resolve any findings before relying on E2EE for sensitive production
   data. Review the existing browser `localStorage` token design in that audit.
5. **Engineering/owner: complete production-readiness gates** before any production
   EXE/installer distribution: env-driven host/port/data paths for packaging, Windows
   service wrapper, redacted rotating file logs, graceful service control, reverse
   proxy/TLS/topology configuration, signed packaging pipeline, clean-VM tests, native
   runtime/TLS-negative/DPAPI tests, and post-provisioning smoke.
6. **Owner: clean up historical external/binary database backups and credentials**
   according to the prior release-gate remediation; do not distribute or commit
   them.

## 7. Exact local start/stop commands

These are the intended commands **after** the owner resolves blockers and the local
server is approved. Right now `run.bat`/launcher will fail closed with sanitized
errors because `CHATAPP_SECRET` is missing and schema v0 is not migrated.

Start:

```bat
cd /d C:\Users\User\ChatApp\python_backend
run.bat
```

Equivalent direct launcher once the virtualenv exists:

```bat
cd /d C:\Users\User\ChatApp\python_backend
venv\Scripts\python.exe -m app.launcher
```

Stop cleanly: press `Ctrl+C` in that console and wait for
`Application shutdown complete` and `Finished server process`; confirm exit code 0.

Verify running (once started):

```powershell
Invoke-RestMethod http://127.0.0.1:8000/api/v1/health
Get-NetTCPConnection -LocalPort 8000 -State Listen
```

Browser URL (once started): `http://127.0.0.1:8000/web/`

## 8. Approval

- **Local deployment approved:** **NO**
- **LOCAL-READY decision:** **NO-GO**
- **Production deployment/migration/EXE distribution:** **NO-GO**
- **What is verified:** hardened configuration/launcher/frontend behavior and all
  isolated automated/browser/API security and E2EE tests above.
- **What must happen before re-review:** complete owner actions 1–3; re-run the
  read-only checks (live database hash unchanged until approved migration, `.env`
  ACL/hash current, config validation passes, database dry run clean after approved
  migration, full tests/browser smoke). Only then update this document to GO.

## 9. Files changed in this local-readiness pass

- `python_backend/app/config.py` — env-driven validated host/port with safe local
  defaults and runtime re-validation.
- `python_backend/app/launcher.py` — new safe local launcher: config/schema preflight,
  sanitized errors, single-instance mutex, graceful signal handling, redaction.
- `python_backend/app/main.py` — direct script execution delegates to launcher.
- `python_backend/run.bat` — secure local launcher invocation; removed automatic
  LAN proxy/public URL/tunnel behavior and hardcoded `0.0.0.0`.
- `python_backend/.env.example` — documented safe host/port defaults and explicit LAN
  opt-in notes.
- `python_backend/web/app.js` — device-list remembered token sent via
  `X-ChatApp-Device-Token` header (no token in URL); API helper merges custom headers.
- `python_backend/web/index.html` — updated `app.js` cache-bust version and matching
  SRI pin.
- `python_backend/tests/test_local_deployment.py` — isolated tests for the above.
- `LOCAL_DEPLOYMENT_GUIDE.md` — local setup, secret provisioning, start/stop,
  verification, troubleshooting, backup warnings.
- `LOCAL_DEPLOYMENT_STATUS.md` — this status/evidence document.

No live database, `.env`, uploads, backups, encryption keys, or credentials were
modified by these changes.
