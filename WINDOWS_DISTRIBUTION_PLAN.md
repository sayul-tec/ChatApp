# ChatApp Windows Distribution and EXE Preparation Plan

Status: **plan only - no production installer or standalone EXE has been built or
distributed.** The existing `cpp_frontend/build/ChatAppClient.exe` and
`cpp_frontend/build_classic/ChatAppClient.exe` are local development builds, not
signed release artifacts. Do not treat them, `ChatAppClient.zip`, or a locally
built Python executable as a production release until every gate in section 11
is satisfied.

This plan covers the two Windows deliverables:

1. **ChatApp Client** - the Qt 6 desktop application, either the Web Shell build
   (default, includes the shared web interface and E2EE DMs) or the smaller
   classic-only build (native widgets; **no E2EE DM support**).
2. **ChatApp Server** - the Python/FastAPI/uvicorn backend plus web assets,
   SQLite database, uploads, and private configuration. A server can run on the
   same Windows PC as the client for a local/single-user setup or on a dedicated
   host for multiple users.

The client must never contain server secrets, SMTP credentials, backup keys,
private E2EE keys, or user data. The backend must never be exposed directly to
the Internet without a TLS-terminating reverse proxy and the controls in
`PRODUCTION_READINESS_PLAN.md`.

## 1. Current packaging facts to preserve

- Backend entry point: `python_backend/app/main.py` (`app.main:app`), started by
  `python_backend/run.bat` through uvicorn. Configuration is loaded by
  `app/config.py` from process environment first, then `python_backend/.env`
  (or explicit `CHATAPP_ENV_FILE`).
- Default runtime paths in development are relative to `python_backend/`:
  `chat.db`, `uploads/`, and `.env`. Do not assume these paths are writable
  inside `Program Files` after packaging.
- Database startup verification is read-only and fail-closed
  (`app/database.py` + `app/db_migrate.py`). Startup must **not** auto-migrate.
  The live legacy database must only be migrated with explicit approval using
  the documented dry-run/snapshot/apply/verify procedure.
- Uploads are validated and served by the application route, not a public
  static directory. Keep the upload directory private and outside the web
  asset tree.
- E2EE is implemented in the web client (`web/e2ee.js` + pinned vendored
  Vodozemac JS/WASM). The server stores signed directory records and encrypted
  envelopes, not DM plaintext for E2EE conversations. The classic native client
  has no E2EE DM support; the full Web Shell client is the supported E2EE client.
- Trusted-device tokens in the classic native client are DPAPI-encrypted in
  QSettings (`cpp_frontend/src/utils/Settings.cpp`); web-shell tokens stay in
  the QtWebEngine profile. Neither should be copied into installers, crash
  dumps, or support bundles.
- Web assets have computed SRI pins and internal SHA-256 integrity checks.
  Any change to `web/index.html`, `reset.html`, `app.js`, `e2ee.js`, `sw.js`,
  or vendored files requires recomputing/retesting pins and the browser suites.

## 2. Backend packaging

### 2.1 Recommended shape

- Freeze the backend with **PyInstaller `--onedir`** (preferred for faster,
  auditable startup and simpler antivirus/code-signing handling) or Nuitka
  standalone. Avoid `--onefile` for the server because self-extraction obscures
  runtime files, slows startup, and complicates incident response.
- Build a small, reviewed launcher entry point (for example
  `python_backend/packaging/server_entry.py`) that imports
  `app.main:app`, runs `uvicorn.run(..., reload=False, workers=1)` with host
  and port read from configuration, and handles graceful shutdown. Do not put
  secrets in launcher arguments.
- Bundle: Python runtime, application code, `requirements.txt` runtime
  dependencies (no dev/test dependencies), and read-only web assets
  (`python_backend/web/`). Verify every hidden import/package data file
  (FastAPI, uvicorn, pydantic/email-validator, SQLAlchemy, passlib/argon2,
  cryptography, python-jose, multipart, websockets, pyotp, qrcode, pywebpush)
  in a clean Windows VM.
- **Do not** bundle `tests/`, `.env`, `venv/`, `chat.db*`, `uploads/`, logs,
  backups, `.git`, or developer tools in the installer. Build from a clean
  staging directory and run a secret/path scanner on the artifact before
  signing.
- Before freezing, make runtime host/port and data paths explicitly
  configurable via environment variables (`CHATAPP_HOST`, `CHATAPP_PORT`,
  `CHATAPP_DATA_DIR`, `CHATAPP_UPLOAD_DIR` or equivalent). Current defaults
  (`HOST = "0.0.0.0"`, `PORT = 8000`, `UPLOAD_DIR = BASE_DIR / "uploads"`,
  default DB path beside `app/`) are development-oriented and must not be
  assumed writable or safe under `Program Files`.
- Keep a single uvicorn worker for SQLite/shared-file operation unless the
  multi-process prerequisites in `PRODUCTION_READINESS_PLAN.md` section 5 are
  implemented and tested. Configure access/error log files with rotation and
  the redaction filter; never log request bodies, Authorization headers,
  WebSocket subprotocols, query tokens, SMTP values, or OTPs.

### 2.2 Server data and installation directories

Use one explicit, operator-chosen data root; do not mix code and mutable data.

| Item | Recommended default for packaged server | Protection |
|---|---|---|
| Program files / frozen backend / web assets | `%ProgramFiles%\ChatApp Server\` | Read/execute for users and service account; administrators write; signed and read-only |
| Private configuration | OS service environment / Windows Credential Manager / secret store; optional `%ProgramData%\ChatApp Server\config\.env` | ACL only service account + Administrators/SYSTEM; never in installer or repo |
| SQLite database (`chat.db`) | `%ProgramData%\ChatApp Server\data\chat.db` | ACL service account + Administrators/SYSTEM; no general user access |
| Uploads directory | `%ProgramData%\ChatApp Server\data\uploads\` | Same ACL as database; excluded from web root |
| Backups / snapshots | Operator-selected protected path, preferably off-host/encrypted; e.g. `%ProgramData%\ChatApp Server\backups\` | Separate key custody; ACL service account + backup operators |
| Logs | `%ProgramData%\ChatApp Server\logs\` | Rotated, redacted, ACL restricted |

For a per-user local install without a service, `%LOCALAPPDATA%\ChatApp\Server\`
may hold data/config with user-only ACL, but document that other processes in
the same user session and administrators can read it. Prefer a dedicated
service account for shared deployments.

### 2.3 Installation and lifecycle

- Install the server as a Windows service (for example WinSW or a Microsoft-
  supported service wrapper) under a dedicated low-privilege account, with
  automatic restart on failure and a dependency on the local SQLite/volume.
  Do not run the service as LocalSystem if a dedicated virtual service account
  can be used.
- Service startup must: load external configuration, validate required settings
  (`CHATAPP_SECRET`, all-or-nothing SMTP/TLS settings), apply log redaction,
  verify database schema read-only, and fail closed with a clear Event Log
  message if anything is missing or outdated. It must not create users, reset
  passwords, rotate keys, or migrate the database.
- Shutdown must stop accepting connections, close WebSockets cleanly, checkpoint
  SQLite/WAL, flush logs, and exit within the service timeout. Test graceful
  restart under load and after power loss.
- Uninstall must preserve `%ProgramData%` databases, uploads, backups, and
  config by default; offer explicit opt-in removal only after a verified
  backup and operator confirmation.

## 3. Client packaging

- Build the full Web Shell client for normal users (E2EE DMs, CSP/SRI web
  assets inside QtWebEngine). The smaller classic build lacks E2EE DMs and
  should be labeled clearly as limited/compatibility-only if distributed.
- `cpp_frontend/build.bat` and `build_classic.bat` already run `windeployqt`
  and copy WebEngine resources/locales. Package the *entire* deployed output
  directory, not only `ChatAppClient.exe`: Qt DLLs, platform/imageformat/tls
  plugins, WebEngine process/resources/locales, `vc_redist.x64.exe` if needed,
  and the application's own resources. Verify on a clean VM with no Qt/Visual
  Studio installed.
- Use a reproducible installer (MSIX or signed Inno Setup/NSIS/WiX). Install to
  `%ProgramFiles%\ChatApp\` by default; keep user settings in
  `%APPDATA%\net_fix.co\ChatApp\` via QSettings/QtWebEngine. Do not pre-seed
  `server.txt` with internal/LAN addresses in a public build; use `server.txt`
  or installer configuration for the operator's server origin(s) only.
- Code-sign every executable and DLL with an EV/standard Authenticode
  certificate, timestamp the signature, and verify with `signtool verify /pa`.
  Sign the installer too. Provide SHA-256 checksums alongside downloads.
- Do not ship developer mode defaults, test credentials, private keys,
  `server.lan.txt`, `server.public.txt`, developer tools, or `CHATAPP_DEV_*`
  environment values. Developer mode remains a local troubleshooting aid only;
  it must show no credentials.
- The release build must keep TLS certificate/hostname verification enabled for
  REST and WebSocket connections, use the one-time `/auth/ws-ticket` flow via the
  `chatapp.v1.<ticket>` subprotocol, and support fallback server lists without
  logging tokens.
- For Web Shell builds, verify the embedded origin allowlist, external-link
  handling, notification/clipboard permissions, and certificate-error refusal.
  Document that clearing the QtWebEngine profile removes local browser session
  and E2EE vault data unless the user has a recovery/backup process.
- The classic client's remembered-device token is DPAPI-encrypted; test
  migration from any legacy plaintext QSettings value and confirm no
  `trusted_token/` plaintext entry remains after first use. Session access and
  refresh tokens stay in memory only for the classic client.

## 4. Configuration and secret handling

- Production secrets must be provisioned outside source, installer, or EXE:
  OS service environment, Windows Credential Manager/DPAPI-backed secret
  store, or an approved secret manager. `.env` is supported for local private
  configuration with owner-only ACL (current user + SYSTEM), never committed.
- Required server secrets/settings: strong `CHATAPP_SECRET` (existing/approved
  value; never auto-generated/rotated), SMTP host/port/user/password/from with
  verified TLS, stable `CHATAPP_E2EE_DIRECTORY_KEY` if pinned externally, and
  backup key custody. Docs/modules/admin settings remain disabled unless
  explicitly provisioned.
- `CHATAPP_SHOW_2FA_CODES` must be absent/0 in production. Do not ship test
  helpers that reveal codes.
- Installer logs, MSI properties, command lines, service recovery dumps, and
  Event Log messages must not contain secret values. Validate redaction and
  sanitize any support/diagnostic bundle before sharing.

## 5. Updates and rollback

- Ship updates as signed installers with monotonically increasing versions;
  include release notes and a migration/backup warning if the database schema
  or E2EE directory format changes.
- Client updates may replace program files and Qt runtime; they must preserve
  `%APPDATA%` settings and local E2EE vault unless a reviewed migration is
  included. Never silently delete the WebEngine profile or IndexedDB vault.
- Server updates: stop service, create and verify a fresh encrypted backup and
  database snapshot, install new program files, run the explicit reviewed
  database migration only if required and approved, start, and run post-update
  checks (health, login, preserved accounts/roles, E2EE directory/envelopes,
  legacy plaintext, uploads). Keep the previous installer/binaries and
  pre-update snapshots for rollback.
- Rollback must restore the previous application version and a compatible
  snapshot to a **new path** first; never overwrite the only copy in place.
  Automatic downgrade/migration reversal is not supported without review.

## 6. Backup and recovery

- Use `backup_chatapp.py` on the packaged data paths with a strong backup
  passphrase supplied only via environment or a private key file. Backups are
  AES-256-GCM authenticated `.zip.enc` archives; keep the passphrase separate
  from the archive and off-host.
- Schedule backups when the service is running only if the SQLite online backup
  API path is used, verify `PRAGMA quick_check`, and test decrypt/restore
  rehearsals regularly on disposable copies. Never overwrite an existing
  restore file; restore to a new path and compare sentinel accounts, roles,
  E2EE records, legacy messages, uploads, and settings before cutover.
- Legacy unencrypted `.zip` backups and old `chat.db.bak-*` files are preserved
  by policy until an authorized operator retires them after verification.

## 7. Windows Firewall and network topology

- Local single-PC mode: bind backend to `127.0.0.1` only (after adding
  configuration for bind address) and do not create an inbound firewall rule.
  The client connects to localhost.
- Shared/remote mode: keep the uvicorn backend bound to loopback or a private
  interface behind a TLS-terminating reverse proxy (IIS/nginx/Caddy) on an
  explicit port. Create a narrowly scoped Windows Defender Firewall rule only
  for the proxy/listener; do not open the SQLite/upload paths or backend admin
  ports. Do not enable UPnP or automatic tunnel exposure in a packaged release.
- Configure `CHATAPP_TRUSTED_PROXIES` to the exact proxy addresses/CIDRs, make
  the proxy set forwarding headers, block direct client access to uvicorn, and
  configure equivalent proxy log redaction (no Authorization, query tokens,
  `Sec-WebSocket-Protocol`, or request bodies).
- Verify TLS with a trusted certificate on the client; self-signed/internal CA
  deployments require explicit certificate deployment, never disabled
  verification.

## 8. Error reporting and support

- Default to local structured logs with rotation and redaction; do not add
  automatic telemetry or crash uploads without explicit opt-in consent and a
  privacy review.
- Service failures should write concise, secret-free messages to the Windows
  Event Log and log directory (for example missing `CHATAPP_SECRET`, schema
  version mismatch, port in use). Include remediation pointers in the installer
  documentation, not secret values.
- If a diagnostic/support bundle is added later, it must be user-initiated,
  previewable, redact credentials/tokens/OTPs/private keys, and exclude `.env`,
  `chat.db`, uploads, and E2EE browser profiles unless the user explicitly
  chooses to include an encrypted backup.

## 9. Artifact and supply-chain checks

Before release, record and verify:

- Clean-room build commands and pinned toolchain versions (Python, Qt, MSVC,
  PyInstaller/Nuitka, installer tool), plus hashes of build artifacts.
- Dependency lock/hash (`pip` constraints plus locked hashes or an approved
  lockfile; npm is not used at runtime, but vendored JS/WASM hashes must remain
  pinned). Review dependency advisories before release.
- Authenticode signatures and timestamping on all EXEs/DLLs/installer; test
  installation, upgrade, repair, rollback, and uninstall in a clean VM.
- Antivirus false-positive scan and smoke tests on a non-developer Windows VM
  with no Python, Node, Qt, or Visual Studio installed.
- Secret scan of the installer contents, generated config, logs, and Git
  history if a repository is later created.
- License notices for Qt, WebEngine/Chromium, Python packages, and vendored
  Vodozemac/WASM.

## 10. Pre-packaging engineering checklist (must be completed first)

1. Add environment-driven `CHATAPP_HOST`, `CHATAPP_PORT`, `CHATAPP_DATA_DIR` /
   upload/DB path configuration, keeping secure defaults and fail-closed
   validation; update tests and `.env.example`.
2. Provide a reviewed service entry point and log-to-file setup with rotation
   and redaction; test graceful shutdown and restart.
3. Decide whether the classic native client ships at all; if yes, document its
   lack of E2EE DMs and test its WS ticket/reconnect, TLS, DPAPI migration, and
   Markdown/embed escaping in a GUI/E2E harness. If not, package only the full
   Web Shell client.
4. Run the full backend, web/Node, browser E2EE, and native build/test suites;
   resolve the pre-existing production blockers (live migration approval,
   credential rotation/provisioning, independent E2EE/WASM audit, multi-worker
   decision, reverse-proxy redaction).
5. Complete an approved backup/restore rehearsal and a dry-run review on a copy
   of the real legacy database before any packaged server touches it.

## 11. Release gates (all required)

- [ ] Security remediation and production readiness blockers approved/closed.
- [ ] No live database migration run without explicit approval and verified
      backups; packaged server fails closed on an unversioned/partial DB.
- [ ] External secret injection and ACLs verified; no secret in installer/EXE/
      logs/source; previously exposed SMTP password rotated and approved
      `CHATAPP_SECRET` provisioned by the owner.
- [ ] Backend/full browser/E2EE test suites pass after final code freeze.
- [ ] Clean-VM install, upgrade, rollback, backup/decrypt/restore, firewall, and
      graceful shutdown tests pass.
- [ ] Independent E2EE/WASM review and reverse-proxy/topology review complete.
- [ ] Signed, checksummed artifacts and release notes approved by the owner.

Until these gates pass, keep ChatApp non-production and do not build or
distribute a production executable/installer.
