# ChatApp End-to-End Encryption (Private Direct Messages)

> **STATUS: NOT PRODUCTION-READY.** This implementation has passed the isolated
> automated tests listed below, but it has **not** received an independent
> cryptographic/security review and has **not** been deployed to the live
> database/server. Do not describe it as production-ready or deploy it to live
> users until an external review is complete, its findings are resolved, and the
> live database and application files have been backed up under the deployment
> checklist below.

Last updated: 2026-12-28 (production-readiness follow-up: explicit fail-closed
migrations, WebSocket ticket subprotocol, CSP/public-IP cleanup, module/docs
secrets fail-closed, audit scope clarification; live deployment still not done)

## 1. Scope and goals

- End-to-end encryption is **mandatory** for new private direct messages (DMs).
- The FastAPI server remains the account/auth service, public-key directory,
  ciphertext relay/storage service, and permission/replay validator. It must not
  receive DM plaintext, private keys, per-message keys, or anything from which
  plaintext can be derived.
- Existing accounts, servers/channels, admin/security features, group calls,
  pending password-reset state (`net_fix` row/cutscene data), backups, and legacy
  plaintext DM history are preserved.
- New group messaging encryption is **not enabled**. Group DMs are rejected for
  encryption and sending rather than falling back to plaintext or a shared group
  password. The planned group protocol is MLS (see section 8).
- The classic C++/Qt client does not implement Olm/E2EE. New plaintext DMs from
  that client are rejected by the backend; users must use the updated web client
  for encrypted DMs. Legacy plaintext DMs remain readable and are labelled.

## 2. Architecture

```
Browser A (updated web client)                    FastAPI backend                         Browser B (updated web client)
┌───────────────────────────────┐   HTTPS/WSS    ┌──────────────────────────┐   HTTPS/WSS ┌───────────────────────────────┐
│ app.js UI                     │ ─────────────► │ Auth (JWT, Argon2id)     │ ◄────────── │ app.js UI                     │
│ e2ee.js (Olm glue, vault)     │                │ E2EE key directory/OTKs  │             │ e2ee.js (Olm glue, vault)     │
│ vodozemac WASM (Olm/Double    │                │ Signature validation     │             │ vodozemac WASM (Olm/Double    │
│ Ratchet, X25519, Ed25519)     │                │ Envelope storage/relay   │             │ Ratchet, X25519, Ed25519)     │
│ AES-GCM-256 encrypted vault   │                │ SQLite: users, devices,  │             │ AES-GCM-256 encrypted vault   │
│ in IndexedDB                  │                │ OTKs, opaque envelopes   │             │ in IndexedDB                  │
└───────────────────────────────┘                └──────────────────────────┘             └───────────────────────────────┘
       private keys/plaintext stay here                    ciphertext + public keys only                 private keys/plaintext stay here
```

### Client (`python_backend/web/e2ee.js`)

- Uses vendored `@kinsh/vodozemac-wasm@0.4.2` (`web/vendor/vodozemac/`), a WASM
  binding to the Rust `vodozemac` implementation (the Matrix Olm successor).
  Only the **Olm** `Account`/`Session` API is used; Megolm group sessions are
  not exposed or used.
- Each browser profile has a local device identity:
  - random 32-hex `device_id` (regenerated if site data is cleared);
  - Olm account with a Curve25519 identity key and Ed25519 signing key;
  - uploaded one-time Curve25519 prekeys (OTKs) and a reusable signed fallback
    prekey (minus any OTK claimed by the server);
  - all private account/session pickles are encrypted at rest in IndexedDB with
    AES-GCM-256 under a **non-extractable** WebCrypto `CryptoKey` stored in
    IndexedDB.
- The encrypted vault also stores:
  - pinned peer device identities (TOFU state, verification and key-change
    warnings);
  - Olm session pickles (per peer device, up to 4 sessions to survive simultaneous
    session initiation);
  - a bounded local decrypted-message cache (last 4000 entries). Olm consumes
    message keys on decryption, so the cache is required for reload/history;
    cached entries are re-validated against `dm_id`, `author_id`, and
    `sender_device_id` before display and fail closed as `INVALID_ENVELOPE` on
    mismatch;
  - the sending device's own sent plaintext (bound to message metadata) because
    an Olm session cannot decrypt ciphertext it authored; other recipient devices
    decrypt their own envelopes normally.
- Identity records, OTK/fallback key signatures, and every message envelope are
  verified with WebCrypto Ed25519 before use. Browsers without WebCrypto Ed25519
  fail closed (cannot verify/send/decrypt).
- Private keys, pickles, plaintext cache, and message keys are never sent to the
  server or logged.

### Server (`python_backend/app/`)

- `e2ee.py`: canonical signing payloads, Ed25519 verification, key-directory
  management, device registration/rotation/revocation, atomic OTK/fallback
  claim, envelope validation and encrypted-DM storage.
- `routers/e2ee.py`: REST endpoints:
  - `GET /api/v1/e2ee/config` (public capabilities; no secrets)
  - `GET /api/v1/e2ee/devices` (authenticated own devices)
  - `POST /api/v1/e2ee/devices` (register/update a device + public keys)
  - `DELETE /api/v1/e2ee/devices/{device_id}` (revoke own device)
  - `GET /api/v1/e2ee/users/{user_id}/devices` (public active directory)
  - `GET /api/v1/e2ee/users/{user_id}/bundle?device_id=...` (bundle: active
    devices with one claimed OTK or fallback key per active device; the sender
    requests bundles for every participant including its own user, so all active
    devices including the sender's current device get an envelope)
- `routers/dms.py` and `ws_handlers.py`: encrypted DM sending over REST and
  WebSocket; legacy plaintext DM sends, attachments, and non-E2EE group DMs are
  rejected. Broadcasts contain opaque per-device envelopes only.
- `models.py` / `database.py`: new tables `e2ee_devices`,
  `e2ee_one_time_keys`, `e2ee_envelopes`; new nullable/defaulted columns on
  `messages`: `protocol_version` (default 0), `sender_device_id`,
  `e2ee_sent_at`.
- `serializers.py`: encrypted messages serialize to `content=""` plus `e2ee`
  metadata and envelopes; legacy rows serialize with `protocol_version=0` so the
  UI labels them “not E2EE”.
- `admin.py`, `ws_handlers.py`, `saved.py`, `channels.py`: envelope cleanup on
  message delete/purge; feature guards block editing, forwarding, saving,
  attachments, voice notes, `/ai`, and encrypted-DM forwarding targets on
  encrypted DMs.
- `security.py` / `routers/auth.py`: Argon2id password hashing defaults
  (`m=65536,t=3,p=4`, argon2id via Passlib), PBKDF2 legacy verification with
  login rehash, and token-version/session invalidation preserved.

### Data model highlights

| Table / columns | Purpose |
|---|---|
| `e2ee_devices` | Public `identity_key` (Curve25519), `signing_key` (Ed25519), `device_signature`, `key_version`, fallback key fields, `revoked_at`, `last_seen_at`. One row per user+device. |
| `e2ee_one_time_keys` | Public OTKs per device with `claimed_at` / `claimed_by`; claimed atomically so each initiating session consumes at most one. |
| `e2ee_envelopes` | One opaque ciphertext envelope per message + recipient user + recipient device, with sender device, protocol (`olm_v1`), envelope type (0 prekey / 1 normal), Ed25519 signature. Unique constraint prevents duplicate recipients. |
| `messages.protocol_version` | `0` legacy plaintext; `1` encrypted (`olm_v1`). New encrypted rows have `content=""`. |
| `messages.sender_device_id`, `messages.e2ee_sent_at` | Bind the message to the sending device and canonical signed time. |

## 3. Protocol details (as implemented)

### Algorithms actually used

| Purpose | Implementation |
|---|---|
| Authenticated key exchange / forward-secret ratchet | **Olm** via `vodozemac` WASM (audited Rust `vodozemac` implementation; `@kinsh/vodozemac-wasm@0.4.2` binding). This is the established Double Ratchet-family implementation; no homemade ratchet. |
| Key agreement | X25519 (Curve25519) inside Olm. |
| Identity signatures | Ed25519 (WebCrypto on client, `cryptography` on server). |
| Key derivation | HKDF-SHA256 inside Olm. |
| Message encryption/authentication | Olm wire format uses **AES-256-CBC + HMAC-SHA256** (not XChaCha20-Poly1305). |
| Password hashing | Argon2id (`argon2-cffi` via Passlib; legacy PBKDF2 rehashed on login). |
| Local vault at rest | AES-GCM-256 via WebCrypto with a non-extractable key in IndexedDB. |

**Deviation to document for reviewers:** the prompt mentioned XChaCha20-Poly1305;
the established maintained implementation used here (Olm/vodozemac) provides
AES-256-CBC + HMAC-SHA256 for message payloads, not XChaCha20-Poly1305. No custom
cipher or cipher negotiation was added to fake compliance.

### Canonical signed payloads

Signatures use UTF-8 strings joined with newline (`\n`); exact payloads live in
`app/e2ee.py` and `web/e2ee.js` and must match byte-for-byte:

- Device record: `ChatApp-E2EE-Device-v1\n<user_id>\n<device_id>\n<identity_key>\n<signing_key>`
- Prekey/fallback: `ChatApp-E2EE-Key-v1\n<user_id>\n<device_id>\n<otk|fallback>\n<key_id>\n<public_key>`
- Envelope metadata + ciphertext:
  `ChatApp-E2EE-Envelope-v1\nolm_v1\n<dm_id>\n<message_id>\n<sender_user_id>\n<sender_device_id>\n<recipient_user_id>\n<recipient_device_id>\n<type>\n<sent_at>\n<body>`

All Base64 fields are validated for expected lengths/decodability. Device IDs
and message IDs are constrained server-side (message IDs are unique 32-hex
values; duplicate/replay message IDs are rejected).

### Encrypted DM send flow

1. Sender client refreshes/validates bundles for both participants (exactly two
   participants required). It verifies every device record and prekey signature
   with Ed25519, checks pinned keys for changes, and refuses to send to a changed
   key until explicitly accepted.
2. Sender claims one OTK (or fallback) per active recipient device and creates
   one Olm ciphertext envelope per recipient device, including the sender's own
   active device(s). Initial messages are type `0` prekey messages; later
   messages are type `1` normal ratchet messages. Each envelope is signed with
   the sender device's Ed25519 key.
3. Client posts `{protocol:"olm_v1", message_id, sender_device_id, sent_at,
   envelopes, reply_to}` (no plaintext content). Server validates:
   - sender device is active and registered to the authenticated user;
   - envelopes cover **every currently active device** of all participants
     (missing/extra/stale-device envelopes rejected);
   - each envelope has valid recipient/type/body/signature for the canonical
     payload;
   - message ID is fresh, envelope types are valid, and plaintext/attachments/
     legacy fields are absent;
   - claimed OTKs/fallback are consumed appropriately (atomic claim).
4. Server stores the message with `content=""` and `protocol_version=1`, stores
   opaque envelopes, broadcasts `MESSAGE_NEW` over WebSocket with only
   ciphertext/envelope metadata (and generic push/notification text such as
   “New encrypted message”), and returns the stored representation.
5. Each recipient device finds its envelope, verifies the sender device key and
   Ed25519 signature, then decrypts with its Olm session. A type `0` envelope
   creates an inbound session using the recipient's matching OTK/fallback. If
   the sender is new, the client refreshes the signed directory (TOFU pinning).
   Sender's own device renders its locally cached plaintext; other devices
   decrypt normally.

### Freshness, forward secrecy, post-compromise security, replay, ordering

- **Freshness/nonces:** each message has a random 128-bit message ID generated
  client-side; Olm supplies fresh ephemeral ratchet keys/IVs and symmetric ratchet
  keys, and each new session claims a fresh OTK/fallback. Server-side duplicate
  `message_id` is rejected; OTK claims are unique/atomic.
- **Forward secrecy / post-compromise security:** provided by Olm's Double
  Ratchet for established sessions; Olm deletes consumed message keys. New
  sessions use one-time/fresh prekeys. Fallback key reuse is a liveness fallback,
  not as strong as a fresh OTK; see limitations.
- **Authentication:** server verifies sender device is active and envelope
  signatures with the registered Ed25519 key; recipient re-verifies sender
  identity key/signature and Olm MAC. Tampered ciphertext, signature, metadata,
  or wrong recipient fail closed; no unauthenticated plaintext is displayed.
- **Replay:** duplicate message IDs are rejected by the server; duplicate
  envelopes/Olm message-key reuse fail decryption; cached plaintext is bound to
  message metadata and rejects mismatches.
- **Out-of-order:** Olm's ratchet retains skipped message keys within a session;
  the client keeps up to 4 sessions per peer device, tries each on decrypt, and
  uses a deterministic canonical session (lowest initiating device ID) for
  sending so simultaneous session initiation converges. Automated tests cover
  out-of-order ratchet decryption order `3,1,2` and simultaneous first-message
  initiation.
- **Known ordering limitation:** a normal (type `1`) message that arrives before
  its initial prekey (type `0`) message cannot create a session; it fails closed
  and is retried on reload/history replay once the prekey is processed. There is
  no live pending-message retry queue.

## 4. Trust model and identity verification

- **TOFU**: first seen device keys are pinned locally per user+device with
  Ed25519 verification and displayed as “Unverified” until the user compares
  fingerprints out-of-band and manually verifies.
- Fingerprints are derived from the device public keys; verification is local
  state in the encrypted vault.
- **Key change:** if a device's identity or signing key changes (or server key
  version rotates with different keys), the peer status becomes “changed”,
  sending to that peer is disabled, incoming messages from the changed key fail
  with `KEY_CHANGED`, and the UI shows “Security key changed”. The user must
  explicitly review/accept the new key in the security dialog; acceptance clears
  old sessions for that device and returns to unverified until manually verified.
- **Revocation:** devices absent from the signed active directory are marked
  inactive for current security status/encryption while their pinned key is kept
  for authenticating old history. If no active device remains, sending is
  disabled (`no_keys` / “Waiting for…”).
- **Server couldn't decrypt proof (operational/design):** server database stores
  only public keys and Olm ciphertext; private identity keys, account/session
  pickles, and plaintext never cross the client boundary. Tests inspect API
  responses, raw SQLite dump, WebSocket/HTTP traffic, browser storage, and server
  logs for plaintext canaries and verify none appear. Cryptographic verification
  in the browser test uses real Olm sessions across three browser profiles.
- **What the server can still do / trust limitations:** a malicious or
  compromised server can withhold/deny messages, observe metadata (participants,
  timing, device/IP), claim/withhold OTKs, serve stale directory views within
  TOFU constraints, and could attempt a first-contact key substitution before
  manual fingerprint verification. There is no key transparency/audit log,
  no out-of-band automatic verification, and no protection against a compromised
  browser/endpoint or same-origin XSS (the non-extractable AES key lives in the
  same origin/IndexedDB and can be used by injected page script). The CSP is not
  hardened as part of this change.

## 5. Preserved behavior and intentional restrictions

Preserved: accounts/auth, servers/channels, group calls, admin panel, security
settings, backups, `net_fix` non-deletable protection, existing pending password
reset row/cutscene data, legacy plaintext DM rows and their history display
(explicitly labelled as not E2EE), replies/reactions/read/deletion where
compatible, and Argon2id password migration.

Intentional restrictions for encrypted DMs:
- no edit, forward, save, thread tools, attachments, voice notes, `/ai`, or
  encrypted-DM forwarding targets (server rejects these too);
- group DMs remain unsupported and disabled for encryption/sending until an MLS
  implementation is integrated (no plaintext or shared-password fallback);
- server-side search/notifications cannot inspect encrypted DM content
  (notifications are generic);
- the classic C++/Qt client cannot send new DMs (plaintext rejected); use the
  updated web client;
- password changes/resets/revocation invalidate auth sessions/tokens/codes/WS
  via existing token-version/session logic. E2EE device registrations are not
  automatically deleted by password change/reset; users should revoke suspect
  devices and contacts should reverify. Device registration/key-change calls
  are protected by the shared `auth_rate_limits` progressive limiter (schema v2);
  successful registrations intentionally count toward the new-device quota.
  (Server cannot erase keys from a compromised device; revocation stops future
  envelopes to it.)
- legacy plaintext DM rows remain server-visible in existing DB/backups; they
  cannot be retroactively made E2EE without destroying/preserving data conflict.

## 6. Migration, backup, and deployment checklist

### Database migration (explicit, fail-closed, live backup required first)

- **Updated 2026-12-28/29:** normal startup no longer runs schema migrations.
  `init_db()` creates a brand-new empty database from metadata; an existing
  database is verified read-only and startup fails closed if it is outdated or
  unversioned. `app/db_migrate.py` provides the explicit migration CLI:
  dry-run by default, `--apply --backup-dir <private-dir>` for versioned
  additive-only DDL inside one `BEGIN IMMEDIATE` transaction with a verified
  SQLite online-backup snapshot (SHA-256 recorded), rollback on failure,
  idempotent re-run, and `--restore-backup <snapshot> --output <new-path>`
  which refuses to overwrite an existing file. Current schema version 2
  (`auth_abuse_protection`) adds the additive `auth_rate_limits` table used by
  the shared authentication-abuse limiter; the live database has not been
  migrated. See `PRODUCTION_READINESS_PLAN.md` sections 2–3 for the reviewed
  live runbook and isolated test evidence.
- Existing additive columns/tables remain nullable/defaulted
  (`messages.protocol_version` default `0`, `sender_device_id` default `''`,
  `e2ee_sent_at` default `''`, etc.); existing rows are untouched and remain
  `protocol_version=0` legacy plaintext. Unknown schema drift aborts rather than
  partially migrating.
- **Do not run `apply_plan.py` against the live database.** It is not part of
  this migration and must not be rerun live.
- Before any live migration/deploy:
  1. Obtain explicit deployment authorization, independent security/cryptographic
     review and resolve material findings; complete the E2EE/WASM audit scope
     in section 10.
  2. Stop the live server cleanly so writes are quiesced. Create and verify a
     fresh encrypted full backup (`backup_chatapp.py`) plus a copy of current
     `python_backend` app files (`app/`, `web/`, `requirements*.txt`), record
     hashes, and rehearse restoration to a new path using disposable copies and
     production-key custody policy. Preserve all existing `chat.db.bak-*` files
     (including the preserved pre-password-reset backup) and legacy backups.
  3. Run `python -m app.db_migrate --db <path>` (dry run), review the JSON plan,
     then `--apply --backup-dir <private-snapshot-dir>`, retain the snapshot and
     copy it to protected off-host storage as required. Re-run dry run to verify
     no pending changes. Record the snapshot SHA-256.
  4. Deploy updated `python_backend/app/`, `web/`, and `requirements.txt`
     (including vendored `web/vendor/vodozemac/`), deploy only through protected
     external secret injection (never plaintext `run.bat` credentials), install
     dependencies into the project venv, and start the new server. Verify
     `/health`, static `.wasm`/JS MIME types, strict CSP/SRI and service-worker
     cache `chatapp-shell-v50`. WebSocket clients must use
     `Sec-WebSocket-Protocol: chatapp.v1.<ticket>`; `?ticket=` is rejected.
  5. Verify preserved live pending password-reset row for `net_fix`, cutscene
     data, accounts/permissions, encrypted conversations/devices/envelopes, and
     legacy plaintext history before opening traffic. Never inspect/print secret
     values in logs or test output.
  6. Smoke-test with isolated accounts: legacy DMs load with “not E2EE” label;
     new DMs require both sides on updated web client; no plaintext appears in
     server logs/DB; no module loads unless `CHATAPP_MODULE_KEY` is explicitly
     strong; docs are disabled unless a strong operator password is configured.
  7. Rollback: stop server, restore the pre-migration snapshot to a NEW path
     with `--restore-backup --output <new-path>`, validate it, then perform an
     operator-approved cutover and restore previous app files if needed; preserve
     post-deploy DB/snapshots for forensics.
- Never expose SMTP credentials from `run.bat` in logs/docs/tests.
  `CHATAPP_SHOW_2FA_CODES`/`dev_code` remain test-only.

## 7. Dependencies and installation

Production (`python_backend/requirements.txt`):
- existing: `fastapi`, `uvicorn[standard]`, `sqlalchemy`, `passlib`,
  `python-jose[cryptography]`, `python-multipart`, `pydantic[email]`,
  `websockets`, `pyotp`, `qrcode[pil]`, `pywebpush`
- added: `argon2-cffi>=23.1.0`, `cryptography>=42.0.0`

Development/test only (`python_backend/requirements-dev.txt`):
- `-r requirements.txt`, `pytest>=8,<10`, `httpx>=0.27,<1` (`websockets` is already
  a runtime dependency). Installed in the project venv for test execution;
  production dependency set is unchanged except the two additions above.

Frontend: no npm build required. Vendored assets checked into
`web/vendor/vodozemac/` (`kinsh_vodozemac_wasm.js`, `.wasm`, `LICENSE`,
`README.md`; package `@kinsh/vodozemac-wasm@0.4.2`, fork of
`dTelecom/vodozemac-wasm`, wrapping Rust `vodozemac`). SHA-256 at packaging:

```
B090772DE9301F819FC3F701A2EE64BA87DFE938D889BA73CAB18383FD3770C8  web/vendor/vodozemac/kinsh_vodozemac_wasm.js
B05699476752705A95100A9C54874BE89B636BD361497B524B798944B401BA12  web/vendor/vodozemac/kinsh_vodozemac_wasm_bg.wasm
CFC7749B96F63BD31C3C42B5C471BF756814053E847C10F3EB003417BC523D30  web/vendor/vodozemac/LICENSE
89F0C37516A430353B7D75BF1B91F2AFE1A47C3A65846DC7CC0A2A48D290AD35  web/vendor/vodozemac/README.md
```

Install with `python_backend\venv\Scripts\python.exe -m pip install -r
python_backend\requirements.txt` (add `requirements-dev.txt` for tests).

## 8. Group encryption architecture (planned MLS)

- Capability endpoint advertises `group_protocol: "mls"` with pending status;
  frontend/backend block group DMs from encryption/sending.
- Planned approach: integrate a maintained MLS (RFC 9420) implementation
  (e.g., OpenMLS bindings) with server acting as delivery service for KeyPackages,
  Commit/Welcome/application messages, and group state; epoch keys and group
  secrets remain client-side; authenticated per-device Ed25519 credentials bind
  to existing device identities; forward secrecy/post-compromise/replay rules are
  delegated to the MLS implementation. No shared-password encryption, no
  homemade group ratchet, and no Olm-Megolm fallback will be used. This is not
  implemented yet.

## 9. Automated tests and results

Run from `python_backend` with the project venv (use a temporary test database;
never point tests at live `chat.db`):

```powershell
# Backend security suite (uses its own temp SQLite DB)
python_backend\venv\Scripts\python.exe -m pytest python_backend\tests\test_e2ee_security.py -q
```

Latest isolated full backend result (2026-12-28): **32 passed**, 2 Passlib
deprecation warnings. `test_e2ee_security.py` covers device registration/signature/
OTK signature rejection; public directory fields/capability/auth; OTK/fallback
freshness & signature; ciphertext-only storage/API/raw SQLite no-plaintext
canary; plaintext/attachment/legacy/protocol rejection; non-participant denial;
replay ID, tamper, transplanted signature, missing/extra envelopes, stale device
list, unknown/revoked sender; key rotation/version/old prekey purge/revocation/
group-DM rejection/device cap; Argon2id + legacy PBKDF2 rehash + password-change
session/refresh invalidation; WebSocket invalid-token close `4401` and plaintext
legacy `604` rejection with no storage. WebSocket ticket tests now use the
single-use ticket in `Sec-WebSocket-Protocol: chatapp.v1.<ticket>`; query
`?ticket=` is rejected. `test_production_readiness.py` adds isolated migration,
backup/restore rehearsal, trusted-proxy IP/CSP, docs/module secret, subprotocol
and log-redaction tests.

Browser real-crypto tests require:
1. Isolated server on `127.0.0.1:8105` with temp DB
   `%TEMP%\opencode\e2ee_ui_test.db` (never live DB), env
   `CHATAPP_DATABASE_URL=sqlite:///...`, `CHATAPP_SHOW_2FA_CODES=1`,
   `CHATAPP_SECRET=<test-only>`.
2. Fresh headless Chrome profiles with CDP ports; main test uses ports
   `9234`–`9236` (profiles `e2ee-ui-profile-a/b/c`); simultaneous/out-of-order
   test uses fresh profiles/ports `9237`–`9238` (`e2ee-sim-profile-a/b`; override
   with `E2EE_SIM_CDP_A`/`E2EE_SIM_CDP_B`).
3. Commands:

```powershell
python_backend\venv\Scripts\python.exe python_backend\tests\browser_e2ee_e2e.py
python_backend\venv\Scripts\python.exe python_backend\tests\browser_e2ee_simultaneous.py
```

Latest results (isolated, 2026-12-28): **`BROWSER_E2EE_E2E_OK`**,
**`SIMULTANEOUS_E2EE_OK`**, and **`BROWSER_SECURITY_UI_OK`**. Coverage:
- three real browser profiles (Alice + two Bob devices): device registration,
  live encryption/decryption to both recipient devices, sender self-echo from
  encrypted cache, replies with authenticated/decrypted quotes, history reload
  from encrypted vault, fresh IDs/ciphertexts, no plaintext canaries in API,
  raw SQLite, WS/HTTP events, localStorage/sessionStorage, raw IndexedDB vault
  JSON, or server logs;
- UI/feature guards: encrypted DM hides edit/forward/save/thread tools, blocks
  attachments and `/ai`; group DMs disabled; manual verification hides warning
  banner; tampered ciphertext/signature → `AUTH_FAILED`; cache metadata mismatch
  → `INVALID_ENVELOPE`; real Olm replay after cache forget → `DECRYPT_FAILED`;
  legacy plaintext row visible with “not E2EE” label;
- key rotation → Alice detects changed key, banner/block, direct override blocked,
  explicit acceptance required; then both Bob devices revoked → peer status
  `no_keys`, send disabled, “Waiting for…” banner;
- simultaneous first-message initiation both ways, follow-up convergence,
  out-of-order ratchet decryption (`3,1,2`), reload/cache verification;
- backend suite covers Argon2id/PBKDF2, WS auth/plaintext rejection, replay,
  directory auth, and server-side validation.

Tests use isolated ports/temp DB; stop test server/Chrome profiles and clean only
temp outputs after verification. (Browser E2E harness emits a harmless
`websockets.sync.client.connect()` deprecation warning.)

## 10. Known limitations and review items (explicit)

1. **No independent review yet** → not production-ready. External review must
   cover protocol implementation and key binding (Ed25519 device signatures to
   Olm Curve25519 identity keys, canonical payload parity client/server,
   directory signature/pinning/rollback, TOFU/key-change UX, terminal revocation),
   server envelope/OTK validation and transactions, real Olm session transitions
   (simultaneous initiation, out-of-order, fallback/OTK draining, replay),
   WASM vendoring/provenance/reproducible-build/dependency/glue/supply-chain
   review against the pinned hashes in section 7, strict CSP/SRI/XSS and
   IndexedDB vault key model, crypto/JS memory-zeroization assumptions, backup/
   migration preservation of ciphertext and legacy plaintext, and migration
   safety. Acceptance requires documented scope/rules, all material findings
   resolved and retested, and updated audit documentation before deployment.
2. **Olm algorithm deviation:** uses AES-256-CBC + HMAC-SHA256, not
   XChaCha20-Poly1305; Olm is a Double Ratchet implementation provided by
   `vodozemac`, not a spec-named “MLS” or custom design.
3. **No group E2EE:** group DMs blocked; MLS planned only. Megolm exists in the
   vendored binding but is deliberately unused.
4. **Legacy plaintext history** remains visible to server/backups and labelled;
   cannot be retroactively encrypted while preserving it.
5. **Local vault is per browser profile/device:** clearing site data creates a
   new identity; old history becomes undecryptable on that profile; there is no
   server-side key backup/recovery. Decrypted cache bounded to 4000 entries;
   older history cannot be re-decrypted after Olm keys are consumed if cache
   evicted/reload loses it.
6. **Multi-tab:** cross-tab vault operations and refresh-token rotation now use
   Web Locks coordination (`chatapp-e2ee-vault-v1` and refresh coordination),
   with synchronization/reload of newer vault state; browsers without Web Locks
   fall back to a single-tab task queue and backend token reuse detection.
   Server-side concurrent sends/requests are handled by transactions/queues.
7. **Ordering:** out-of-order within an established Olm session and simultaneous
   initiation are handled; a live prekey-dependent type-1 message arriving before
   prekey type-0 fails closed until history reload retry. Sessions per peer
   capped at 4; fallback key re-use weakens one-time property.
8. **OTK draining / fallback reuse:** `/bundle` claims an OTK as a separate
   authenticated request before the sender submits the message; any authenticated
   user can request a victim's bundle and consume available OTKs without sending
   a message. Clients replenish OTKs and the signed fallback key preserves
   availability, but repeated draining forces fallback reuse and reduces prekey
   freshness. Rate limiting/OTK accounting is a review item.
9. **Device revocation/password changes:** password change/reset invalidates
   tokens/sessions/codes/WS but does not automatically remove E2EE devices;
   revoke manually and reverify. Device revocation is terminal: server wipes
   stored device/prekey material, revokes linked sessions, retains a signed
   directory tombstone, and rejects re-registering the revoked device ID.
   Revocation is server-directory enforcement, not remote erasure of keys already
   on a compromised device; directory is signed/revisioned with client pinning,
   no transparency log.
10. **Metadata/availability:** server sees user IDs, device IDs, timing, IP,
   group/server membership; can deny service or withhold messages; notifications
   generic. Attachments/voice/edits/forwards/saves/AI/search are intentionally
   unavailable for encrypted DMs and server enforces.
11. **Classic C++/Qt client** lacks E2EE DM support; plaintext DMs rejected.
12. **Browser support:** requires WebCrypto Ed25519 (fail closed otherwise),
    IndexedDB, WebAssembly; older browsers may be unsupported.
13. **Live deployment not performed:** live server/DB untouched by this work;
    live backup/migration/deploy checklist above must be followed only after
    review and approval. Do not claim production readiness before then.

## 11. Modified / added files

Backend (`python_backend/`):
- `requirements.txt` (added `argon2-cffi>=23.1.0`, `cryptography>=42.0.0`)
- `requirements-dev.txt` (new; test-only `pytest`, `httpx`)
- `app/e2ee.py` (new core E2EE directory, claims, validation, storage)
- `app/routers/e2ee.py` (new REST routes)
- `app/models.py` (new E2EE tables; message protocol/device/time columns)
- `app/database.py` (startup schema verification; no automatic mutation of existing DB)
- `app/db_migrate.py` (explicit dry-run/apply migration CLI, snapshot/rollback/restore-to-new-path)
- `app/ip_utils.py`, `app/log_redaction.py` (server-observed/trusted-proxy IPs and log redaction)
- `app/routers/servers.py`, `app/routers/users.py`, `app/config.py`, `app/module_loader.py`
  (trusted-address join throttle, legacy client-ip route ignores body, docs/module fail-closed secrets)
- `app/main.py` (router registration)
- `app/routers/dms.py` (encrypted DM REST send/history + rejection guards)
- `app/ws_handlers.py` (encrypted WS send, immutable encrypted edits, envelope cleanup; generic notifications)
- `app/serializers.py` (E2EE envelopes metadata; legacy protocol 0 handling)
- `app/routers/saved.py` (encrypted save/forward restrictions)
- `app/routers/admin.py` (E2EE envelope cleanup on deletes/purges)
- `app/routers/channels.py`, `app/routers/servers.py`, `app/ws_manager.py`,
  `app/routers/auth.py`, `app/security.py` (preserved auth/security/session
  invalidation, Argon2id/rehash, integration and cleanup fixes)
- `tests/test_e2ee_security.py` (new backend security pytest suite)
- `tests/browser_e2ee_e2e.py` (new three-browser real-crypto E2E harness)
- `tests/browser_e2ee_simultaneous.py` (new simultaneous-initiation / out-of-order harness)

Frontend (`python_backend/web/`):
- `web/e2ee.js` (new browser Olm/vault/identity/envelope module)
- `web/app.js` (E2EE UI integration, DM send/render/verify guards)
- `web/index.html`, `web/style.css` (security UI/banner/modal, E2EE states)
- `web/sw.js` (cache v50 includes `e2ee.js` and vendored WASM assets)
- `web/index.html` (SRI pins, `app.js?v=45`), `web/app.js` (subprotocol tickets, removed third-party IP lookup)
- `web/vendor/vodozemac/` (new vendored `@kinsh/vodozemac-wasm@0.4.2`
  JS/WASM + LICENSE/README)
- `web/voice.js` (existing voice work retained; no encrypted-voice claim)

Documentation:
- `E2EE_SECURITY.md` (this document)
- `SECURITY_REMEDIATION_REPORT.md`, `PRODUCTION_READINESS_PLAN.md`, `README.md`

Live database/server files, backups, `run.bat` secrets, and legacy
`apply_plan.py` were not modified.
