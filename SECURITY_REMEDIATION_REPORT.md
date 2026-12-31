# ChatApp Security Remediation Report

**Status:** NOT PRODUCTION-READY — DO NOT DEPLOY OR RUN `apply_plan.py`.
Security remediation, production-readiness hardening, shared authentication-abuse protection, database migration-tooling repair, credential/environment-configuration hardening, and isolated verification are complete for this pass. No production migration, deployment, live secret rotation, live account/password change, upload deletion, or backup deletion was performed. In the 2026-12-29 credential pass, existing SMTP settings were moved unchanged (not rotated, not reprinted) from `run.bat` to an owner-only private `.env`; legacy weak docs credentials were removed because config already rejected them; historical dev log leaks were redacted. The actual database at `python_backend/chat.db` was inspected read-only in the prior pass and confirmed to be an unversioned pre-v2 schema (no `auth_rate_limits`, no `schema_migrations`, `PRAGMA user_version=0`); it remains untouched. The startup error is expected fail-closed behavior until the explicit, approved version-2 migration is reviewed and applied and `CHATAPP_SECRET` is supplied/approved. In the final 2026-12-29 native-client/distribution pass, the C++/Qt client was hardened for TLS verification, single-use WebSocket ticket authentication and reconnect, DPAPI-protected remembered-device tokens, header-based device-token transport, elimination of embedded/displayed dev credentials, and native RichText escaping/link-scheme restrictions; both client builds compile, and a Windows EXE/installer preparation plan (`WINDOWS_DISTRIBUTION_PLAN.md`) was added without building or distributing a production package. See `PRODUCTION_READINESS_PLAN.md` for remaining blockers and required approvals before any live operation.

## Verification Summary

All tests ran against isolated temporary SQLite databases, temporary upload/backup directories, and fresh temporary Chrome profiles. Browser suites and the isolated HTTP/WebSocket smoke test were rerun in the final 2026-12-29 native-client/distribution pass. The isolated server, browsers, temporary database, and profiles were stopped/removed afterward. No live credential values are reproduced in this report; live `chat.db` was inspected read-only only (unchanged `user_version=0`, 51 tables, no `schema_migrations`/`auth_rate_limits`, size 4,968,448 bytes, SHA-256 `FE15AC7CAC24F867A25B4B88CA6BF4E0F1C6932D1C5BDAB09FB51EB3776BAEB3`).

| Check | Result |
|---|---|
| `python -m compileall -q app tests` | Passed |
| `pytest -q tests` | **65 passed** (54 prior + 10 secret/configuration + 1 new native-client/device-header regression), 2 Passlib deprecation warnings, 81.93s (final rerun) |
| `node tests/frontend_e2ee_logic_checks.mjs` | **FRONTEND_E2EE_LOGIC_OK** |
| `node --check web/app.js web/e2ee.js` | Passed (`NODE_SYNTAX_OK`) |
| `python tests/browser_e2ee_e2e.py` | **BROWSER_E2EE_E2E_OK** (final pass, isolated server/DB + fresh Chrome profiles) |
| `python tests/browser_e2ee_simultaneous.py` | **SIMULTANEOUS_E2EE_OK** (final pass) |
| `python tests/browser_security_ui.py` | **BROWSER_SECURITY_UI_OK** (final pass; isolated server log: 0 ticket-subprotocol hits, 0 query-token hits) |
| Isolated HTTP/WebSocket smoke test (`test_backend.py`) | **28 passed, 0 failed** against temporary server/DB; uses ticket subprotocol and verifies legacy plaintext DM rejection |
| Native C++/Qt builds (`build_classic.bat` and `build.bat`) | Both **succeeded** (Qt 6.8.3/MSVC); no signed release/installer built |
| Native GUI/network/TLS/DPAPI runtime integration | Not executed; covered by static regression assertions + successful compilation only (see H-10..H-12, M-06/M-07) |

Current asset integrity pins (recomputed after final edits):
- `web/e2ee.js`: `987614e6ede254f20b63a9f9312225804119238d7b3568179a5d68ded8032b27`
- `web/app.js`: `951dc8eb3bd552f95697ec9d1359e029cdc52f7749c8534e1194211bb8e7715d`
- vendored E2EE JS (`@kinsh/vodozemac-wasm@0.4.2`): `b090772de9301f819fc3f701a2ee64ba87dfe938d889ba73cab18383fd3770c8`
- vendored E2EE WASM: `b05699476752705a95100a9c54874be89b636bd361497b524b798944b401ba12`

Run these checks again if any pinned asset changes; use the asset-pin refresh helper before running the suites. The browser server log check confirmed no ticket subprotocol/query value leaked and no module loaded without `CHATAPP_MODULE_KEY`.

## Database Startup Error and Migration Repair (2026-12-29)

- **Root cause:** The configured SQLite database is `C:\Users\User\ChatApp\python_backend\chat.db` (4,968,448 bytes; read-only inspection only). It has 51 user tables, `PRAGMA quick_check = ok`, `PRAGMA user_version = 0`, no `schema_migrations`, and no `auth_rate_limits`. Its schema matches the pre-v2 model except for two known legacy differences: extra column `cutscenes.scheduled_at` and missing indexes `ix_channels_thread_root_id` / `ix_messages_bot_id`. Startup verification correctly requires schema version 2 and failed closed with `SchemaOutdatedError` because the existing database had never been explicitly migrated to add `auth_rate_limits`.
- **Fixes in `app/db_migrate.py`:** dry-run now opens a read-only connection and writes nothing; migration state is validated against allowed v1/unversioned migration histories and `PRAGMA user_version`; unknown tables, unknown extra columns (except the preserved legacy `cutscenes.scheduled_at`), unknown missing core columns/tables, incompatible types/constraints/indexes, empty `schema_migrations`, inconsistent metadata, and newer versions are rejected instead of guessed; partially migrated databases (for example `auth_rate_limits` present before v2 or missing/corrupt in a database stamped v2) are rejected without repair. Supported legacy additive tables/columns/indexes are explicitly allowlisted. Apply acquires a migration lock, begins `BEGIN IMMEDIATE` before planning and backup, snapshots the exact pre-migration state with SQLite online backup, verifies snapshot `PRAGMA quick_check`, row counts, `PRAGMA user_version`, and SHA-256 before any DDL, applies additive table/column/index operations plus schema metadata in the same transaction, re-verifies the complete target schema and `quick_check` inside the transaction, and rolls back everything on failure. Startup remains read-only/fail-closed and never migrates an existing database.
- **Coverage added in `tests/test_database_migration.py` (6 tests, all passing):** actual-like unversioned legacy dry-run read-only/CLI; full apply preserves every row across all existing tables, creates and validates `auth_rate_limits` columns/indexes/constraints, verifies the complete pre-migration snapshot, proves limiter compatibility, idempotence, and startup verification; explicit CLI apply; partial migration rejection; unknown/incompatible/inconsistent schema rejection; backup failure, stale lock, fault rollback, and restore rehearsal. All tests use temporary SQLite files.
- **No live database change:** `chat.db` remains unversioned and unmigrated; do not start the updated backend against it until the approved migration runbook is executed. The exact dry-run, apply, backup, and restore commands are documented in `PRODUCTION_READINESS_PLAN.md` section 2 and were not run against the actual database.

---

## P0 / Critical Findings

### C-01 — Fallback/default signing secret allowed startup with a weak key
- **Original severity:** P0 / Critical.
- **Fix:** `app/config.py` fails closed when `CHATAPP_SECRET` is missing, shorter than 32 characters, or a known/default value; there is no built-in fallback secret.
- **Files modified:** `python_backend/app/config.py`.
- **Regression test:** `tests/test_security_regressions.py::test_c01_chatapp_secret_fails_closed_for_missing_weak_and_known_defaults` — **PASSED**.
- **Remaining limitation:** Operators must generate and provision a strong secret externally. Production secret management and rotation are documented in `PRODUCTION_READINESS_PLAN.md` section 4.

### C-02 — Built-in superadmin / fixed `dev_testing` credentials and bypasses
- **Original severity:** P0 / Critical.
- **Fix:** Removed fixed superadmin and dev-testing configuration constants and auth branches. Superadmins are accepted only through an explicit comma-separated `CHATAPP_SUPERADMINS` setting. `permissions.is_developer` always returns `False`; `twofa_email.py` dev helpers return `False`; dev login/challenge/fixed-code branches removed from `routers/auth.py`. `create_dev_testing.py` is retired and exits nonzero. No built-in accounts are created.
- **Files modified:** `python_backend/app/config.py`, `python_backend/app/permissions.py`, `python_backend/app/twofa_email.py`, `python_backend/app/routers/auth.py`, `python_backend/create_dev_testing.py`.
- **Regression test:** `tests/test_security_regressions.py::test_c02_no_builtin_superadmin_or_fixed_dev_account_bypass` — **PASSED**.
- **Remaining limitation:** Existing databases may still contain historical accounts (for example a pre-existing account named `dev_testing`); they receive no special privileges or fixed credentials. Account cleanup/migration remains an operator decision and was not performed on live data.

### C-03 — Unrestricted active uploads and unsafe static serving
- **Original severity:** P0 / Critical.
- **Fix:** Added `validate_upload_bytes` which rejects active content (HTML/SVG/XML/script/executables/SVG-like content), rejected dangerous extension components anywhere in the filename, Pillow-validates raster images, canonicalizes stored extensions (images/media/documents/unknown `.bin`) with random server-side names, and enforces size limits. Applied to attachments, channel files, avatars, and server icons. Attachment metadata URLs are restricted to local `/uploads/<safe-name>` or the configured upload base and content types are allowlisted. Removed `StaticFiles` mount for `/uploads`; added a hardened serving route with traversal/name validation, inline only verified stored images and passive media, and forced attachment with `X-Content-Type-Options: nosniff`, `Content-Security-Policy` sandbox rules, and cross-origin protections for everything else. CORS defaults to same-origin unless explicit origins are configured.
- **Files modified:** `python_backend/app/routers/uploads.py`, `python_backend/app/routers/users.py`, `python_backend/app/routers/channels.py`, `python_backend/app/routers/servers.py`, `python_backend/app/attachments.py`, `python_backend/app/main.py`.
- **Regression tests:**
  - `test_security_regressions.py::test_c03_uploads_reject_active_content_and_serve_attachments_safely` — **PASSED**
  - `test_security_regressions.py::test_c03_channel_file_avatar_and_server_icon_use_same_validation` — **PASSED**
  - `test_security_regressions.py::test_c03_payload_attachments_reject_remote_and_traversal_urls` — **PASSED**
- **Remaining limitations:** Unknown/unrecognized bytes that are not active content are stored as passive `.bin` attachments; existing legacy upload files are not deleted or rewritten, but serving is hardened for all `/uploads` files. No live upload directory was modified or cleaned.

---

## High Findings

### H-01 — Stored XSS through admin-authored cutscene/story HTML and CSS
- **Original severity:** High.
- **Fix:** Added server-side `app/html_safety.py` using an HTMLParser allowlist that rebuilds only safe tags/attributes, strips event attributes/styles/dangerous URLs/SVG/entities after decoding, and forces `rel="noopener noreferrer"` on `target="_blank"` links. CSS sanitization iteratively strips comments/backslash escapes/controls/`<`/`>` and removes `@import`, `url()`, `expression()`, bindings, `javascript:`/`data:`, image-set/cross-fade/element, and `</style` vectors. Applied on cutscene/story read paths and admin write paths. Client `web/app.js` has matching inert-template DOM allowlist sanitizer and strengthened CSS sanitizer; safe link rel is enforced even when input supplies a malicious `rel`.
- **Files modified:** `python_backend/app/html_safety.py`, `python_backend/app/cutscenes.py`, `python_backend/app/stories.py`, `python_backend/app/routers/admin.py`, `python_backend/web/app.js`.
- **Regression tests:**
  - `test_security_regressions.py::test_h01_server_html_and_css_sanitizers_block_xss_vectors` — **PASSED**
  - `test_security_regressions.py::test_h01_cutscene_and_story_delivery_sanitizes_legacy_rows_on_read` — **PASSED**
  - `tests/browser_security_ui.py` client sanitizer assertions — **PASSED** (`BROWSER_SECURITY_UI_OK`).
- **Remaining limitation:** Sanitization is intentionally allowlist-limited; admin content that uses previously unrestricted tags/styles will be stripped. No legacy stored rows were deleted; they are sanitized at delivery and upon admin write.

### H-02 — Unsigned/rollback-able E2EE public directory and device key substitution
- **Original severity:** High.
- **Fix:** Backend now returns a signed, revisioned effective directory with server Ed25519 signature (`directory_key`, `directory_signature`), monotonic revision, signed device records (device ID, identity key, signing key, key version, device name, device signature), and revoked device tombstones. Server signing key derives from `CHATAPP_SECRET` or pinned `CHATAPP_E2EE_DIRECTORY_KEY`. Directory and bundle responses expose signed directory metadata; client verifies server signature, pins the server key, rejects rollback/conflicting same-revision fingerprints, verifies device signatures, and rejects changed server keys.
- **Files modified:** `python_backend/app/e2ee.py`, `python_backend/app/routers/e2ee.py`, `python_backend/web/e2ee.js`, `python_backend/web/app.js`.
- **Regression tests:**
  - `test_security_regressions.py::test_h02_signed_revisioned_directory_and_tamper_detection` — **PASSED**
  - `tests/frontend_e2ee_logic_checks.mjs` canonical directory signature, tamper, rollback, key-change, and device-signature checks — **PASSED** (`FRONTEND_E2EE_LOGIC_OK`).
- **Remaining limitations:** The server signing key must be managed/pinned stably; automated server-key rollover/key-transparency distribution is not implemented. First contact with a peer device remains TOFU/unverified until users verify fingerprints out of band.

### H-03 — New/untrusted devices and key changes lacked explicit approval; revoked devices could be resurrected
- **Original severity:** High.
- **Fix:** Backend registration rejects permanently revoked device IDs and records key changes; signed directories include active devices and revoked tombstones. Client now applies a first-contact TOFU baseline (initial devices remain sendable but unverified), marks later newly appearing devices `pending_approval` and blocks normal sending until explicit `approveDevice`, requires explicit `acceptKeyChange` for changed identity/signing keys (discarding the stale Olm session for that device), and permanently treats revoked device IDs as non-resurrectable. UI shows pending-new-device and key-change banners/modals with explicit approval/review actions and disables send while blocked.
- **Files modified:** `python_backend/app/e2ee.py`, `python_backend/app/routers/e2ee.py`, `python_backend/web/e2ee.js`, `python_backend/web/app.js`.
- **Regression tests:**
  - `tests/frontend_e2ee_logic_checks.mjs` TOFU baseline, pending approval, key change, revoked tombstone/resurrection, conflicting revision checks — **PASSED**.
  - `tests/browser_security_ui.py` real-browser pending-device banner/blocked send/approval flow — **PASSED** (`BROWSER_SECURITY_UI_OK`).
  - `tests/browser_e2ee_e2e.py` existing key-change and revocation flows — **PASSED** (`BROWSER_E2EE_E2E_OK`).
- **Remaining limitations:** TOFU first-contact devices are intentionally usable before out-of-band fingerprint verification; explicit user verification is still needed for the strongest assurance. Group E2EE is not enabled.

### H-04 — Refresh tokens were long-lived/reusable; logout did not revoke sessions
- **Original severity:** High.
- **Fix:** Added session models (`AuthSession`, `RefreshToken`, `WebSocketTicket`, `E2EEDeviceSession`). Access/refresh JWTs carry `sid`/`jti`; session-active validation checks on requests. Refresh tokens are single-use, rotated on refresh, stored hashed, and reuse is detected with session/token revocation. Logout revokes the session and refresh tokens. Password reset, password change, and reactivation invalidate sessions. Frontend coordinates refresh rotation across tabs with Web Locks.
- **Files modified:** `python_backend/app/models.py`, `python_backend/app/database.py`, `python_backend/app/security.py`, `python_backend/app/deps.py`, `python_backend/app/routers/auth.py`, `python_backend/web/app.js`.
- **Production-readiness follow-up:** `app/database.py` startup auto-migrations were replaced by `app/db_migrate.py` (fail-closed startup verification; explicit dry-run/apply; versioned additive migration; online-backup snapshot with SHA-256; transactional rollback; restore-to-new-path). See `PRODUCTION_READINESS_PLAN.md` section 2.
- **Regression tests:** `tests/test_security_regressions.py::test_h04_refresh_rotation_reuse_detection_logout_and_session_isolation` and `test_e2ee_security.py::test_argon2id_legacy_rehash_and_session_invalidation` — **PASSED**; migration tests in `test_production_readiness.py` — **PASSED**.
- **Remaining limitations:** No live database migration was run. Bearer JWTs remain bearer credentials while valid before expiry; existing browser token storage model was preserved. Cross-tab coordination degrades if the browser lacks the Web Locks API. Cross-process WebSocket socket closure is not instantaneous (≤15s DB revalidation on idle sockets or next frame); see production plan section 5.

### H-05 — JWT exposed in WebSocket URL; long-lived socket authorization
- **Original severity:** High.
- **Fix:** WebSocket authentication requires a short-lived single-use opaque ticket issued by `POST /api/v1/auth/ws-ticket`, consumed atomically, validated for expiry/session, and never carries a JWT. `/ws?token=...` remains rejected; query-string `?ticket=` is now also rejected. The web client sends `Sec-WebSocket-Protocol: chatapp.v1.<ticket>` and the server echoes the single accepted subprotocol. The socket loop revalidates the session/token version using DB state and closes stale sockets (4401); same-process session/device revocation closes tracked sockets via `ws_manager.close_session`. Frontend fetches a fresh ticket before opening the socket. Added `app/log_redaction.py` (installed in lifespan) to redact ticket/token/auth/query secrets from backend logs.
- **Files modified:** `python_backend/app/main.py`, `python_backend/app/routers/auth.py`, `python_backend/app/models.py`, `python_backend/app/ws_manager.py`, `python_backend/app/log_redaction.py` (new), `python_backend/web/app.js`, `python_backend/web/index.html`, `python_backend/web/sw.js`.
- **Regression tests:**
  - `tests/test_security_regressions.py::test_h05_websocket_uses_single_use_ticket_never_jwt_url` (updated for subprotocol + query-ticket rejection) — **PASSED**
  - `tests/test_e2ee_security.py::test_websocket_requires_auth_and_rejects_plaintext_dm` — **PASSED**
  - `tests/test_production_readiness.py::test_websocket_ticket_subprotocol_and_log_redaction` — **PASSED**
  - Real-browser E2EE suites authenticated WebSockets via subprotocol tickets — **PASSED**; isolated server logs checked for no ticket subprotocol/query leakage.
- **Remaining limitations:** Reverse proxies must not log handshake headers (especially `Sec-WebSocket-Protocol`) or query strings containing credentials; configure equivalent upstream redaction. Cross-process live socket revocation propagation and multi-process presence/broadcast remain limitations (production plan section 5). External/native clients must use the ticket subprotocol flow before deployment.

### H-06 — Device revocation did not terminally wipe keys or revoke linked sessions
- **Original severity:** High.
- **Fix:** Device revocation is terminal: marks `revoked_at`, wipes stored identity/signing/device-signature/fallback keys and all one-time keys, revokes linked auth sessions and refresh tokens, closes linked WebSockets, and retains the device ID as a signed directory tombstone. Re-registering a revoked device ID is rejected. Device-key rotation does not transfer session linkage to the rotating session, so a key-rotation session cannot accidentally revoke unrelated sessions; original device-session linkage is preserved for revocation handling.
- **Files modified:** `python_backend/app/e2ee.py`, `python_backend/app/routers/e2ee.py`, `python_backend/app/models.py`, `python_backend/app/routers/auth.py`.
- **Regression test:** `tests/test_security_regressions.py::test_h06_revocation_is_terminal_wipes_keys_and_invalidates_sessions` — **PASSED**; real-browser `browser_e2ee_e2e.py` revoked-device directory/sending check — **PASSED**.
- **Remaining limitations:** Existing historical encrypted messages/ciphertext rows associated with a revoked device are preserved for data integrity; revocation prevents future directory use and wipes server-held keys, not ciphertext history.

### H-07 — Weak web CSP, no SRI, and unverified E2EE JS/WASM execution
- **Original severity:** High.
- **Fix:** Added strict web CSP headers (no inline script allowance; `script-src 'self' blob: 'wasm-unsafe-eval'`; `connect-src 'self' ws: wss:`; other restrictive directives). Extracted inline theme/reset scripts to external `theme-init.js` and `reset.js`. Added computed `sha384` SRI pins for external JS/CSS in `index.html` and `reset.html`; bumped service-worker shell cache to v50 and included `theme-init.js`. Added pinned SHA-256 verification in `app.js` for `e2ee.js` and in `e2ee.js` for vendored `@kinsh/vodozemac-wasm@0.4.2` JS/WASM before fetch execution; pinned hashes are checked after every asset edit.
- **Production-readiness follow-up:** Removed `api.ipify.org`/`api6`/`api64` public-IP lookups and `reportPublicIp()` from `web/app.js`; CSP no longer conflicts with the client feature. `/users/me/client-ip` ignores client-supplied bodies and records server-observed address only; `ip_utils.py` trusts forwarding headers only from explicitly configured `CHATAPP_TRUSTED_PROXIES` (XFF walked right-to-left skipping trusted hops), and the server-join throttle uses the same trusted-address logic. Updated `app.js?v=45`, service-worker cache v50, SRI, pins.
- **Files modified:** `python_backend/app/main.py`, `python_backend/web/index.html`, `python_backend/web/reset.html`, `python_backend/web/theme-init.js`, `python_backend/web/reset.js`, `python_backend/web/sw.js`, `python_backend/web/app.js`, `python_backend/web/e2ee.js`, `python_backend/app/ip_utils.py`, `python_backend/app/routers/users.py`, `python_backend/app/routers/servers.py`.
- **Regression tests:**
  - `tests/test_security_regressions.py::test_h07_web_csp_sri_and_e2ee_asset_integrity` — **PASSED**
  - `tests/test_production_readiness.py::test_csp_resolution_removes_ipify_and_client_supplied_ip_trust` — **PASSED**
  - `tests/frontend_e2ee_logic_checks.mjs` tampered vendored WASM rejected before execution — **PASSED**
  - Browser E2EE suites and browser security UI loaded pages under CSP/SRI and verified vendor integrity — **PASSED**.
- **Remaining limitations:** No independent review of the vendored WASM binary was performed (audit requirements in production plan section 7). Operators must configure `CHATAPP_TRUSTED_PROXIES` for the actual reverse-proxy topology; raw TCP tunnels without forwarding headers may record loopback/no IP. Strict CSP permits only self/WS/WSS connections.

### H-08 — Backups were unencrypted/unauthenticated and could use weak/missing keys
- **Original severity:** High.
- **Fix:** Reworked `backup_chatapp.py` to produce encrypted/authenticated `.zip.enc` archives using chunked AES-256-GCM with authenticated header/AAD, Argon2id key derivation (PBKDF2 fallback), and explicit key input via `CHATAPP_BACKUP_KEY` or `--key-file`, refusing missing/weak keys. Added `--decrypt`/`--output` streaming decrypt and zip integrity verification; tampering/wrong key fails authentication. Pruning targets new encrypted backups only and preserves legacy unencrypted `.zip` archives and historical backups.
- **Files modified:** `backup_chatapp.py`.
- **Production-readiness follow-up:** Added automated backup/decrypt/extract/restore rehearsal test on disposable DB + uploads in `tests/test_production_readiness.py`:
  - `test_backup_restore_rehearsal_preserves_accounts_permissions_e2ee_and_legacy_history` — **PASSED** (verified accounts/password-hash rows/token versions, server admin role/custom permissions, encrypted DM device/envelope/ciphertext, legacy plaintext, attachment row/upload bytes, cutscene template, password-reset state, auth session, DB quick_check, and clean migration dry-run on restored copy).
- **Regression tests:** `tests/test_security_regressions.py::test_h08_backup_requires_strong_key_encrypts_and_detects_tampering` — **PASSED**; `test_h08_backup_pruning_never_deletes_legacy_zip` — **PASSED**.
- **Remaining limitations:** No production backup or restore was run. Operators must provision strong backup keys separately from archives and rehearse with disposable copies using production custody policy. Legacy unencrypted `.zip` files remain until an operator archives/removes them after approval; the tool does not auto-convert legacy backups.

### H-09 — Authentication/verification endpoints lacked shared throttling and leaked account-state distinctions
- **Original severity:** High.
- **Fix:** Added `python_backend/app/auth_abuse.py`, a shared database-backed progressive limiter, and wired it into all authentication, verification, re-confirmation, and new-device registration endpoints. Added the additive `auth_rate_limits` table/model and schema version 2 (`auth_abuse_protection`). Generic response constants are centralized in `auth_abuse.py`; the limiter stores only HMAC-SHA256 bucket IDs (raw usernames, emails, codes, and IPs are never persisted).
- **Protected routes and mappings:**
  - **Login:** `POST /api/v1/auth/login` (account+IP pair, account across IPs, IP across accounts; case/NFKC-normalized identifier; unknown and existing-wrong-password both verify a dummy hash and return `GENERIC_LOGIN_ERROR`; deactivated accounts return the same 401) and `POST /api/v1/auth/login/code` (IP and normalized-code secret buckets).
  - **Registration:** `POST /api/v1/auth/register` (IP, normalized username, normalized email buckets; NFKC+casefold email storage/lookup; case-insensitive username/email conflict checks; generic 409 detail for username/email conflicts and concurrent `IntegrityError`; password hash computed before conflict checks to reduce timing signal; successes clear per-identifier buckets but not the IP bucket).
  - **Email verification/resend:** `POST /api/v1/auth/login/email/verify`, `POST /api/v1/auth/login/email/resend`, `POST /api/v1/users/me/2fa/email/start`, and `POST /api/v1/users/me/2fa/email/verify` (pair/account/IP limits; invalid/expired/locked/wrong code cases all return `GENERIC_VERIFICATION_ERROR`; resend cooldowns return generic 429 + `Retry-After`).
  - **Two-factor authentication:** `POST /api/v1/auth/login/2fa`, `POST /api/v1/users/me/2fa/enable`, `POST /api/v1/users/me/2fa/disable`, plus TOTP/backup-code branches in `POST /api/v1/auth/sudo/verify` and `POST /api/v1/auth/reactivate/verify` (pair/account/IP limits; generic verification failures; backup codes remain single-use; successful verification clears reset-on-success buckets).
  - **Password reset:** `POST /api/v1/auth/password/forgot` and `POST /api/v1/auth/password/reset` (normalized email; pair/account/IP limits on send and guess; known/unknown/deactivated/recent/expired/wrong cases share the same response/error; non-issuing forgot paths for unknown/deactivated/recent emails perform a dummy Argon2 hash to reduce the password/code-hash timing signal; successful reset still consumes the code, resets the password, revokes sessions/refresh tokens, and clears reset-on-success buckets).
  - **Secret-word/current-password re-confirmation:** no dedicated “secret word” endpoint exists; the actual equivalents are protected: `POST /api/v1/users/me/password` (current password), `DELETE /api/v1/users/me` (password confirmation), `POST /api/v1/auth/sudo/verify` (password/TOTP/email code), and `POST /api/v1/auth/sudo/start` (email resend throttle). Failures return `GENERIC_CURRENT_PASSWORD_ERROR` or `GENERIC_VERIFICATION_ERROR`.
  - **New-device verification:** no server-side new-device approval endpoint exists (approval is client-side TOFU/key-change UX over the signed directory); the actual server-side device verification/registration path `POST /api/v1/e2ee/devices` is protected with pair/account/IP buckets whose successful registrations intentionally count (`reset_on_success=False`) to stop key-change spam.
  - **Reactivation:** `POST /api/v1/auth/reactivate/start` and `/verify` are protected; deactivated login/refresh behavior does not expose account state beyond the generic authentication failure.
- **Shared limiter properties:** short SQLite `BEGIN IMMEDIATE` transactions (15s busy timeout) atomically reserve attempts before expensive verification; a blocked request or threshold-triggering request consumes nothing from non-triggering buckets; limits use temporary progressive cooldown tiers (for example login pair 5 attempts/15m then 30s, 2m, 10m, 30m, 1h; account 20/hour then 60s, 5m, 15m), with strike decay after 24h; no permanent lock column or manual unlock; rows expire automatically; best-effort 50k row cap never evicts currently blocked rows; identity normalization is Unicode NFKC + `casefold()`, so casing variants share buckets.
- **Files modified/added:** `python_backend/app/auth_abuse.py` (new), `python_backend/app/models.py`, `python_backend/app/db_migrate.py`, `python_backend/app/routers/auth.py`, `python_backend/app/routers/users.py`, `python_backend/app/routers/e2ee.py`, `python_backend/app/password_reset.py`, `python_backend/app/twofa_email.py`, `python_backend/tests/conftest.py` (new), `python_backend/tests/test_auth_abuse_protection.py` (new), `python_backend/tests/test_production_readiness.py`.
- **Regression tests (all PASSED in isolated SQLite temp DBs; 16 tests in `test_auth_abuse_protection.py` plus updated migration test):**
  - Progressive cooldown tiers, strike decay, and reset-on-success: `test_progressive_cooldowns_reset_on_success_and_expire_strikes`.
  - Concurrent thread atomicity and multiprocessing worker/account-rotation atomicity: `test_concurrent_threads_cannot_race_past_shared_threshold`, `test_multiple_worker_processes_share_account_protection_across_ips`.
  - Login generic errors, casing variants, IP rotation/account lock, success reset, and deactivated-account generic behavior: `test_login_limits_generic_errors_case_variants_and_cross_ip_account_lock`, `test_login_success_resets_progressive_failures_but_not_ip_flood`, `test_deactivated_login_is_generic_and_reactivation_flow_still_works`.
  - Superadmin login-code normalized-secret/cross-IP throttling, generic errors, and valid formatted-code sign-in compatibility: `test_login_code_limits_generic_errors_and_valid_code_recovery`.
  - Registration limits, normalized email storage/lookup, generic username/email conflicts, and case-insensitive identifiers: `test_registration_rate_limits_generic_conflicts_and_case_insensitive_email`.
  - Password forgot/reset generic enumeration resistance and preserved recovery/session revocation: `test_password_forgot_and_reset_limits_are_shared_and_generic`, `test_recovery_flow_still_resets_password_revokes_sessions_and_logs_in`.
  - Email codes, resend, 2FA TOTP/backup-code enable/disable, and trusted-device flow: `test_email_code_setup_login_limits_and_legitimate_flow`, `test_totp_two_factor_limits_and_success`, `test_totp_enable_and_disable_verification_are_rate_limited`.
  - Current-password/sudo re-confirmation: `test_secret_word_password_confirmation_and_sudo_limits`.
  - New-device E2EE device registration across IPs with existing directory preserved: `test_new_device_verification_registration_limits_across_ips`.
  - Additive v1→v2 migration adds only `auth_rate_limits`, snapshots first, preserves rows, is idempotent: `test_schema_v1_to_v2_migration_adds_shared_limiter_and_preserves_data`; production-readiness legacy migration test updated to include the new table.
- **Remaining limitations:**
  - **Temporary targeted denial remains possible by design:** a distributed attacker can deliberately fill an account/IP bucket and make a legitimate user wait for a bounded cooldown (progressive tiers up to 15m/1h; no permanent lock). This is the deliberate trade-off to stop guessing; edge rate limiting/alerting is still recommended.
  - **Registration existence signal:** because existing registration auto-logs-in, a 200 success versus generic 409 conflict still distinguishes an available identifier from an existing one even though the error does not identify which field. Eliminating that oracle requires an email-verification-gated or deferred-account registration flow, which was not changed here to preserve existing behavior.
  - **Timing side channels:** login unknown-user verification and non-issuing forgot-password paths use a dummy Argon2 hash, but SMTP/email delivery and resend paths cannot guarantee strict constant-time behavior. Response bodies/details are generic.
  - **Test-only code visibility:** `CHATAPP_SHOW_2FA_CODES=1` adds `dev_code`/test-only fields to challenge responses when enabled; it must never be enabled in production.
  - **Deployment scope:** the shared limiter requires a file-backed SQLite database shared by all workers; it is not a Redis/multi-host limiter and SQLite write contention could become a throughput limit under extreme attack. Large multi-node deployments should replace/back the limiter with an edge/Redis atomic limiter.
  - **No live schema migration:** the live database remains untouched and will fail closed on startup until the approved explicit version-2 migration is run.

---

## Medium Findings

### M-01 — Over-broad/uncoordinated one-time-key claims and bundle key exposure
- **Original severity:** Medium.
- **Fix:** Public directory endpoint never claims one-time keys. Bundle endpoint supports `claim=false` (signed directory only) and targeted `target_device_id` so a client claims only the device needing a new Olm session; OTK claiming is atomic/retried to avoid duplicate use, and claims are rate-limited per user/target. Bundle responses include the signed directory metadata rather than untrusted unsigned key lists.
- **Files modified:** `python_backend/app/e2ee.py`, `python_backend/app/routers/e2ee.py`, `python_backend/web/e2ee.js`.
- **Regression tests:**
  - `tests/test_security_regressions.py::test_m01_directory_does_not_claim_keys_targeted_claims_consume_only_requested_device` — **PASSED**
  - `tests/test_e2ee_security.py::test_onetime_key_claim_is_fresh_and_falls_back` — **PASSED**.
- **Remaining limitations:** The one-time-key claim limiter remains process-local/in-app and is not a distributed global quota. General authentication brute-force/verification abuse protection is now shared in SQLite (H-09), but the E2EE claim limiter would still multiply effective limits across workers unless moved to the shared limiter/broker (production plan section 5).

### M-02 — Local decrypted-message cache retained too long / vault stayed unlocked indefinitely
- **Original severity:** Medium.
- **Fix:** Client cache TTL reduced to 15 minutes (`DEFAULT_CACHE_TTL_MS`) and idle auto-lock to 20 minutes (`DEFAULT_IDLE_LOCK_MS`); `pruneDecryptedCache` removes expired cached plaintext, activity listeners touch the vault, `lockVault` unloads account/vault/wrapping key and marks locked, and a manual `lock()` API was added.
- **Files modified:** `python_backend/web/e2ee.js`.
- **Regression tests:** `tests/frontend_e2ee_logic_checks.mjs` cache TTL/prune and idle-lock clears memory/locks — **PASSED**; browser E2EE reload/decrypt cached-history test still passes — **PASSED**.
- **Remaining limitation:** After an idle/manual lock, the current UI requires a reload to re-unlock/reinitialize the local vault; this is intentionally fail-closed but less convenient. Locked TTL/idle limits are client-side protections, not server-enforced message retention.

### M-03 — Decrypted cache did not bind/verify against authenticated envelope metadata
- **Original severity:** Medium.
- **Fix:** Cache entries now store envelope metadata/digest and verify bindings against incoming encrypted message metadata; `verifyCachedMessage` verifies the sender device envelope Ed25519 signature asynchronously (and cache matching rejects author/device/DM/envelope digest mismatches) before cache reuse.
- **Files modified:** `python_backend/web/e2ee.js`.
- **Regression tests:** `tests/frontend_e2ee_logic_checks.mjs` metadata mismatch, digest mismatch, wrong signer key, tampered envelope body checks — **PASSED**; real-browser tampered signature/cache metadata mismatch rejection test — **PASSED**.
- **Remaining limitation:** Cache integrity relies on the browser's local encrypted vault and WebCrypto; a fully compromised same-origin browser session is outside this mitigation's scope.

### M-04 — Concurrent tabs could race vault/refresh-token rotation
- **Original severity:** Medium.
- **Fix:** Added cross-tab Web Locks coordination (`chatapp-e2ee-vault-v1` exclusive lock for vault operations) and frontend refresh-token rotation coordination, plus backend single-use rotated refresh tokens with reuse detection. Vault synchronization reloads newer encrypted vault state and prunes caches after changes.
- **Files modified:** `python_backend/web/e2ee.js`, `python_backend/web/app.js`, `python_backend/app/routers/auth.py`, `python_backend/app/security.py`.
- **Regression tests:** `tests/frontend_e2ee_logic_checks.mjs` confirms exclusive Web Lock request/task result; `test_security_regressions.py::test_h04_refresh_rotation_reuse_detection_logout_and_session_isolation` — **PASSED**; browser E2EE multi-page/simultaneous suites — **PASSED**.
- **Remaining limitation:** Browsers without the Web Locks API fall back to a single-tab task queue; cross-tab mutual exclusion then depends on backend token rotation/reuse detection and browser storage semantics rather than lock exclusivity.

### M-05 — WebSocket/internal errors leaked details; DM typing lacked participant check
- **Original severity:** Medium.
- **Fix:** WebSocket handlers return generic `"Internal server error"` rather than `str(exc)` for unexpected internal errors. DM typing events verify the sender is a participant in the DM before being accepted. (Also removed duplicate `is_online` implementation in `ws_manager.py`.)
- **Files modified:** `python_backend/app/ws_handlers.py`, `python_backend/app/ws_manager.py`.
- **Regression test:** `tests/test_security_regressions.py::test_m05_ws_internal_errors_do_not_leak_and_dm_typing_requires_participant` — **PASSED**.
- **Remaining limitation:** Generic error responses reduce leakage but server-side logs should still avoid printing secrets/plaintext; backend log-redaction filter and browser E2EE log checks passed.

---

## Production-Readiness Hardening Added This Pass

- **Safe schema migrations:** `app/db_migrate.py` explicit CLI with read-only dry-run and explicit `--apply`, fail-closed read-only startup verification, strict v1/unversioned legacy detection and partial/unknown-schema rejection, versioned additive tables/columns/indexes, verified pre-migration snapshot (quick_check, row counts, user_version, SHA-256) taken while `BEGIN IMMEDIATE` is held, single-transaction rollback, idempotency, and restore-to-new-path; schema version 2 adds `auth_rate_limits` plus the two missing legacy indexes; tests cover actual-like schema inspection, full-table row preservation, auth_rate_limits columns/indexes/constraints, E2EE/plaintext preservation, partial/incompatible rejection, backup/lock/fault rollback, restore overwrite refusal, startup refusal without mutation, and v1→v2 migration preservation.
- **Shared authentication-abuse protection (H-09):** `auth_rate_limits` + `auth_abuse.py` provide cross-thread/cross-process atomic progressive cooldowns for login, registration, email/2FA verification, password reset, current-password/sudo re-confirmation, reactivation, and new-device registration; generic responses, identifier/email normalization, dummy login verification hash, and isolated concurrency/IP-rotation/casing/enumeration tests.
- **Secrets/config fail-closed:** `app/config.py` docs password has no default; weak/known values disable `/docs`, `/redoc`, `/openapi.json` (404). `app/module_loader.py` has no default module key; unset/weak keys load no modules (avoids automatically executing `modules/first.py` blocking `input()` and other unreviewed modules).
- **Public IP privacy/CSP:** removed `api.ipify.org` and client-reported IP trust; server-observed IP with explicit `CHATAPP_TRUSTED_PROXIES`; join throttle hardened against direct header spoofing.
- **WS ticket/log hygiene:** ticket moved from URL to subprotocol; query rejected; log-redaction filter; browser assets/cache version/pins updated.
- **Automated backup restore rehearsal:** encrypted backup → decrypt → extract → compare/preserve → clean migration plan test on disposable copies.
- **Documentation:** `PRODUCTION_READINESS_PLAN.md` created; `E2EE_SECURITY.md` and `README.md` updated for migration, audit, and WebSocket/docs notes.

### Modified/added files in this pass (all workspace edits uncommitted; no git repo)

- `python_backend/app/db_migrate.py` (new; hardened explicit migration/dry-run/backup/rollback/restore tooling; schema version 2 adds `auth_rate_limits` and legacy additive indexes)
- `python_backend/app/database.py`
- `python_backend/app/ip_utils.py`
- `python_backend/app/auth_abuse.py` (new shared limiter)
- `python_backend/app/models.py` (adds `AuthRateLimit`)
- `python_backend/app/routers/auth.py`
- `python_backend/app/routers/users.py`
- `python_backend/app/routers/e2ee.py`
- `python_backend/app/password_reset.py`
- `python_backend/app/twofa_email.py`
- `python_backend/app/routers/servers.py`
- `python_backend/app/log_redaction.py` (new)
- `python_backend/app/ws_manager.py`
- `python_backend/app/main.py`
- `python_backend/app/config.py`
- `python_backend/app/module_loader.py`
- `python_backend/web/app.js`
- `python_backend/web/index.html`
- `python_backend/web/sw.js`
- `python_backend/tests/conftest.py` (new limiter-table test isolation)
- `python_backend/tests/test_auth_abuse_protection.py` (new 16-test auth-abuse suite)
- `python_backend/tests/test_database_migration.py` (new 6-test migration regression suite)
- `python_backend/tests/test_production_readiness.py` (new/updated migration coverage)
- `python_backend/tests/test_e2ee_security.py`
- `python_backend/tests/test_security_regressions.py`
- `SECURITY_REMEDIATION_REPORT.md`
- `PRODUCTION_READINESS_PLAN.md` (new)
- `E2EE_SECURITY.md`
- `README.md`

---

---

## Credential and Environment Configuration Hardening (2026-12-29)

### Root cause (redacted findings)

- `python_backend/run.bat` contained plaintext deployment credentials: SMTP host/port/username/password assignments (plus comments describing the Gmail app password) and developer-docs username/password assignments. No credential value is reproduced in this report.
- The docs credential was a legacy known/default value that was also documented in `python_backend/chatapp_bot/README.md`; `app/config.py` already rejected it, so docs were disabled (404) rather than exposed, but the credential was still stored in plaintext in the launcher.
- The previous config layer read only process environment variables and had no `.env` loader; SMTP settings were not validated as a complete set, invalid/partial values could silently disable delivery, and placeholder values were not explicitly rejected.
- `app/emailer.py` logged and printed emailed 2FA/password-reset codes when SMTP was not configured, and logged raw exception strings. Historical dev logs (`backend_fixed.err.log`, `backend_fixed.out.log`) therefore contained a legacy SMTP login address and a dev-mode 2FA code print. Those lines were redacted in place during this pass.
- `app/log_redaction.py` did not cover generic `PASSWORD=...`/SMTP key-value assignments, URL userinfo, exact configured secret values, or formatted exception tracebacks.
- There were no `.gitignore`, no `.env`, and no `.env.example` files. A Git metadata check found no `.git` repository in the workspace root, backend, frontends, or tunnels directory, so there were no tracked files or Git history to inspect/purge here. No credential was committed by this pass.
- Other launcher and tunnel `.bat`/`.ps1` files were audited for credential assignments; no additional literal SMTP/API/password assignments were found. `app/push.py` VAPID constants are database setting names, not private keys. Legacy test scripts contain synthetic test values only.

### Implementation summary

- **Safe `.env` loading (`app/env_loader.py`, new):** dependency-free parser for UTF-8/UTF-8-BOM `.env` files supporting comments, optional `export`, single/double-quoted values, and escaped quotes/backslashes; no shell execution or variable interpolation; rejects malformed lines, invalid variable names, NUL/control characters in values, missing explicit env files, and oversized files; error messages include only filename/line and never values. Existing process environment variables win unless `override=True`; `CHATAPP_ENV_FILE` can point to an explicit private file (and must exist when set). `app/config.py` loads `python_backend/.env` (or `CHATAPP_ENV_FILE`) before reading any configuration.
- **Startup validation (`app/config.py`):** `CHATAPP_SECRET` is required (≥32 chars, not known default/weak/placeholder) and is never logged. SMTP configuration is all-or-nothing: if any SMTP setting is supplied, `CHATAPP_SMTP_HOST`, `CHATAPP_SMTP_USER`, and `CHATAPP_SMTP_PASSWORD` must be present; port must be 1–65535; control characters and placeholder credentials are rejected; `CHATAPP_SMTP_SECURITY` accepts only `starttls` or `ssl` (default `ssl` for port 465, otherwise `starttls`); sender defaults to SMTP user. `validate_runtime_config()` is called in the FastAPI lifespan before DB initialization. Docs password placeholders/weak values keep docs disabled. No secrets are printed in errors.
- **SMTP/TLS/log redaction (`app/emailer.py`, `app/log_redaction.py`):** removed all console printing/code logging for email fallback; only explicit test-only `CHATAPP_SHOW_2FA_CODES` API behavior remains. Email delivery uses `ssl.create_default_context()` with `check_hostname=True` and `verify_mode=ssl.CERT_REQUIRED` for both STARTTLS and implicit TLS (`SMTP_SSL` on 465). Exceptions are sanitized before logging (configured secrets, SMTP username/password, recipient, code, password assignments, URL userinfo, Authorization headers, token patterns) and failures return `False` without raising into login/reset flows. `SensitiveLogFilter` now registers exact configured secrets and scrubs exception tracebacks as well as messages.
- **Secure launcher (`python_backend/run.bat`):** removed every plaintext credential and credential comment; no password/secret arguments are passed to Python. It creates/activates the venv and installs requirements, reapplies owner-only ACL to `.env` via `scripts/protect_secret.ps1` (fails closed if that fails), validates config with `python -c "import app.config"`, then starts uvicorn with existing LAN proxy/public URL behavior preserved. `.env` is loaded by the application process, not injected into CLI argv.
- **Private local `.env`:** created `python_backend/.env` by moving the existing SMTP host/port/username/password values from the old launcher (values unchanged; not rotated; not reprinted). The legacy weak docs credentials were removed because config already rejected them and docs remain disabled. `CHATAPP_SECRET` was not present in process, user or machine environment and was intentionally **not generated or rotated**; the file contains a note that the operator must add the existing/approved strong secret before starting. Owner-only Windows ACL was applied with inheritance disabled (current user + `SYSTEM` only) and verified with `Get-Acl`.
- **Examples/ignore/helper:** added `python_backend/.env.example` with placeholder values only (`CHANGE_ME...`), root `.gitignore` covering `.env*`, private keys/certificates, credentials/secrets directories, databases/backups/uploads/logs, and dependencies (while unignoring `.env.example`), and `scripts/protect_secret.ps1` for owner-only Windows file permissions.
- **Documentation/scripts:** updated `README.md` and `python_backend/chatapp_bot/README.md` with secure `.env`/Windows ACL setup and removed the legacy default docs credential from documentation. Sanitized the two historical log files containing leaked dev 2FA code/email lines.
- **Test isolation/tests:** `tests/conftest.py` now points tests at an empty temporary env file and clears sensitive `CHATAPP_*` variables before app imports so tests never load production `.env`/credentials or a production database. Added `tests/test_secret_configuration.py` with 10 tests: missing/weak/placeholder secrets fail closed; partial/invalid/placeholder SMTP fails closed without value leakage; safe `.env` parsing/override/error handling; valid config loading and OS-env precedence; SMTP port/TLS mode/validation; verified-TLS email delivery and reset/OTP message generation; failure/unconfigured mode never logs/prints secrets/codes; redaction of credentials/URLs/tokens/exception tracebacks; isolated full startup/auth/email-verification/OTP/password-recovery flow; launcher/example/gitignore hygiene.

### Modified/added files in this pass

- `python_backend/app/env_loader.py` (new)
- `python_backend/app/config.py`
- `python_backend/app/emailer.py`
- `python_backend/app/log_redaction.py`
- `python_backend/app/main.py`
- `python_backend/run.bat`
- `python_backend/.env` (private, local, owner-only ACL; moved existing SMTP values; not committed)
- `python_backend/.env.example` (new; placeholders only)
- `python_backend/chatapp_bot/README.md`
- `README.md`
- `scripts/protect_secret.ps1` (new)
- `.gitignore` (new; workspace root)
- `python_backend/tests/conftest.py`
- `python_backend/tests/test_secret_configuration.py` (new; 10 tests)
- `python_backend/backend_fixed.err.log`, `python_backend/backend_fixed.out.log` (redacted historical leaked lines)
- `SECURITY_REMEDIATION_REPORT.md`, `PRODUCTION_READINESS_PLAN.md`

### Potentially compromised credentials and rotation procedure (not executed automatically)

1. **SMTP login username + app password (highest priority):** these were stored in plaintext in `run.bat`, which may be copied, backed up, indexed, or read by other users/processes. Treat both as potentially compromised. After explicit operator approval: sign in to the mail provider's account security/app-password page (for Gmail: `https://myaccount.google.com/apppasswords`), revoke the old app password, create a new dedicated app password for ChatApp, update `python_backend/.env`'s `CHATAPP_SMTP_PASSWORD` (or inject via the OS/secret store) without echoing it, reapply ACL, restart the backend, test 2FA/password-reset delivery, and confirm the old app password no longer works. Never print/paste/commit the new value; manual rotation was intentionally not performed.
2. **Legacy docs credential:** it was a publicly documented weak/default value. Config already disabled docs and it was removed from `run.bat`/`.env`/README. If `/docs` is actually needed, provision a new unique strong `CHATAPP_DOCS_PASSWORD` (≥16 chars) through private env after approval and serve only behind TLS/access control; do not reuse the legacy value.
3. **`CHATAPP_SECRET`:** not found in process/user/machine env or files and not changed/generated here. Do not reuse the known old default. Supply the existing approved production value unchanged if it exists elsewhere; if none exists, obtain explicit approval for initial provisioning/rotation because changing it invalidates existing access tokens, keyed rate-limit buckets, and potentially E2EE directory key material. Never log it.
4. **Historical artifacts:** the old launcher text may still exist in OS snapshots, terminal history, backup copies, or copies outside this workspace; restrict/delete those copies under change control and rotate credentials first. Legacy `chat.db` backups and recovery directories are preserved untouched and may contain user data/old configs; do not commit or expose them.

### Windows setup instructions

1. From `C:\Users\User\ChatApp`, copy `python_backend\.env.example` to `python_backend\.env`.
2. Fill required values (`CHATAPP_SECRET` existing/approved value; SMTP host/user/password/from; optional docs/module settings only if needed) using placeholders as a guide. Never put real values in tracked files, scripts, command-line arguments, or logs.
3. Apply owner-only permission: `powershell -NoProfile -ExecutionPolicy Bypass -File scripts\protect_secret.ps1 -Path python_backend\.env`; verify `icacls python_backend\.env` shows only your user and `SYSTEM` with inheritance disabled.
4. Alternative OS/service environment injection is supported (process/user/machine/service environment or a secret manager); the app reads existing environment variables before `.env`. If using `setx`/PowerShell, avoid shared shell history/echo and prefer a restricted service/secret store; never pass secrets as command-line arguments. Process environment wins over `.env`, so remove stale overrides when rotating.
5. Validate without opening `chat.db`: `cd python_backend && .\venv\Scripts\python.exe -c "from app.config import validate_runtime_config; validate_runtime_config(); print('Configuration validation OK')"` (this prints no secret values). `run.bat` performs this check automatically before uvicorn.
6. Keep `CHATAPP_SHOW_2FA_CODES` unset/0 in production; use TLS/HTTPS termination and do not expose backend directly.

### Git hygiene and history cleanup guidance

- No Git repository was found in this workspace (`git` metadata absent in root/backend/frontends), so there was no tracked-file/history audit to perform and no history was rewritten. Added root `.gitignore` to prevent future commits of `.env`, env variants (`.env.example` explicitly allowed), private keys/certs, credentials/secrets directories, databases, backups, uploads, logs, and dependency/cache directories.
- Before any future commit: run `git init` only if intended, verify `git check-ignore -v python_backend/.env` ignores it, run `git status --short` and `git ls-files` for accidental secrets, and run a secret scanner (`gitleaks`/similar) on the staged tree. Never commit `.env`, `.pem`, `.key`, backup archives, logs, or databases.
- If an earlier copy of this project is in Git history containing `run.bat`/SMTP/docs secrets: (a) treat credentials as compromised and rotate them first; (b) back up/mirror the repository; (c) purge with `git filter-repo --replace-text replacements.txt` (replacement rules replace secret values with `***REMOVED***`; alternative: BFG `--replace-text`) and expire/reclone; (d) force-push with team coordination, invalidate old clones/forks/PR caches; (e) verify `git log -p -S "<old-secret-name>"`/new clone history shows no secret; (f) notify collaborators. No such cleanup was executed because no repository exists here.

### Verification results (this pass)

- `python -m compileall -q app tests` — **passed**.
- `pytest -q tests` - **64 passed**, 2 Passlib deprecation warnings, **92.31s** (credential-pass rerun; 54 prior + 10 new secret/configuration regression tests; new file alone: 10 passed in 10.05s). Final pass result: **65 passed** in 81.93s (final validation results above).
- `node tests/frontend_e2ee_logic_checks.mjs` — **FRONTEND_E2EE_LOGIC_OK**.
- `node --check web/app.js web/e2ee.js` — **passed** (no output).
- Isolated new test confirms config from temp `.env` starts FastAPI against temp SQLite and preserves registration/login, email 2FA setup/verification, emailed OTP login, password forgot/reset (with wrong/old-password rejection). Browser suites were not rerun in the credential pass; they were rerun successfully in the final native-client/distribution pass (final validation results above).
- Actual `python_backend/.env` ACL was verified: owner `DESKTOP-8IPKA14\User`, inheritance disabled, ACEs only `NT AUTHORITY\SYSTEM` (FullControl) and `DESKTOP-8IPKA14\User` (FullControl). No live `chat.db` was opened/modified, no migration run, no live secret printed/rotated, and no production credential was placed in command-line arguments.

### Remaining risks

- SMTP credentials were previously plaintext and must be rotated under operator approval; until then they remain potentially compromised.
- `CHATAPP_SECRET` is not configured in this workspace; the backend will fail closed at startup until the operator supplies the existing/approved value through `.env`/OS environment. This pass did not generate or rotate it. Live `chat.db` is also still unversioned/pre-v2, so backend startup remains fail-closed pending approved migration/backup rehearsal; no database/account data was changed.
- `.env` ACL protects only against other local accounts on this machine; same-user processes, administrators, malware, backups, crash dumps, and OS compromise can still read it. Prefer a secret manager/service account in production and rotate on exposure.
- Historical copies outside the workspace/recovery backups may still contain old credentials; they were not enumerated/deleted. Legacy logs in this workspace were sanitized, but no guarantee is made about external/offline backups.
- `CHATAPP_SHOW_2FA_CODES` remains test-only opt-in and must stay off in production; SMTP delivery depends on OS trust store for certificate verification.
- Prior remaining limitations still apply: no independent E2EE/WASM audit, multi-worker live socket/presence/limiter gaps, reverse-proxy redaction/topology, disabled group DMs, legacy plaintext DMs, and unexecuted live migration/backup-key rehearsal.

---

## Native Windows Client and Distribution Hardening (2026-12-29)

### Findings fixed in this pass

#### H-10 - Native client disabled TLS certificate/hostname verification
- **Original severity:** High.
- **Root cause:** `cpp_frontend/src/network/ApiClient.cpp::onSslErrors` called `reply->ignoreSslErrors()` and `WebSocketClient.cpp::onSslErrors` called `m_socket.ignoreSslErrors()` (comments described this as "for development"). This allowed REST credentials/bearer tokens and WebSocket tickets to be sent to an unverified TLS endpoint.
- **Fix:** Removed both `ignoreSslErrors()` calls. SSL errors now log the certificate error and emit the existing error signal while the reply/socket remains rejected; WebSocket TLS keeps `QSslSocket::VerifyPeer`. No "accept invalid certificate" bypass remains in either client.
- **Files modified:** `cpp_frontend/src/network/ApiClient.cpp`, `cpp_frontend/src/network/WebSocketClient.cpp`.
- **Verification:** Static regression assertions (no `ignoreSslErrors`, TLS-failure strings present) and successful classic/full native builds. A live C++ TLS-negative integration test was not run.

#### H-11 - Native WebSocket authentication and reconnect did not follow the ticket transport
- **Original severity:** High (authentication exposure and broken post-migration native connectivity).
- **Root cause:** The classic client still opened `/ws?token=<JWT>` (now rejected by the server), while the WebSocket reconnect timer looped back into its own scheduling method without reopening the socket.
- **Fix:** `ApiClient::createWsTicket` calls `POST /api/v1/auth/ws-ticket`; `MainWindow::connectWebSocket` fetches a fresh short-lived ticket and opens the socket with `Sec-WebSocket-Protocol: chatapp.v1.<ticket>`; `WebSocketClient` remains fail-closed without a ticket. `reconnectRequested()` now asks the owner for a new single-use ticket on bounded backoff, failed initial handshakes are retried, and server-origin failover obtains a ticket from the new origin. Logout/origin changes invalidate in-flight ticket callbacks. JWTs are no longer placed in any WebSocket URL.
- **Files modified:** `cpp_frontend/src/network/ApiClient.h`, `ApiClient.cpp`, `WebSocketClient.h`, `WebSocketClient.cpp`, `cpp_frontend/src/ui/MainWindow.h`, `MainWindow.cpp`.
- **Verification:** Static source assertions, successful classic/full native builds, and the isolated backend HTTP/WebSocket smoke test (28/28 checks, including ticket issuance/connection and legacy plaintext DM rejection). The C++ GUI/network client itself was not run end-to-end against a server in this pass.

#### H-12 - Remembered-device token stored in plaintext and sent in URL query strings
- **Original severity:** High.
- **Root cause:** The classic client stored `trusted_token/<username>` in plaintext QSettings and sent it as `GET /api/v1/auth/devices?current_token=...`; such tokens can persist in registry files, proxy logs, and access logs. Backend log redaction did not cover `current_token`, `device_token`, `trusted_token`, or `temp_token`.
- **Fix:** `Settings::trustedToken/setTrustedToken` now encrypt remembered-device tokens with Windows DPAPI current-user scope plus application entropy, migrate legacy plaintext entries once and remove the plaintext value, and fail closed (do not write plaintext) on encryption failure. `ApiClient::getDevices` sends `X-ChatApp-Device-Token` as a request header instead of a query parameter. The backend `GET /auth/devices` reads the header first and retains the legacy query parameter only for older clients (bounded length, header precedence). Query/JSON redaction now covers `current_token`, `device_token`, `trusted_token`, and `temp_token`.
- **Files modified:** `cpp_frontend/src/utils/Settings.h`, `cpp_frontend/src/utils/Settings.cpp` (new), `cpp_frontend/CMakeLists.txt` (adds `Settings.cpp` and `Crypt32`), `cpp_frontend/src/network/ApiClient.cpp`, `python_backend/app/routers/auth.py`, `python_backend/app/log_redaction.py`.
- **Verification:** Backend regression test confirms header transport marks the current device, legacy query still works, and header takes precedence; redaction test covers new query/JSON tokens; static assertions cover DPAPI/header implementation; native builds succeed. Automated tests do not exercise live Windows DPAPI migration from a real legacy QSettings entry or old-client compatibility beyond the backend test.

#### M-06 - Web shell developer mode embedded and displayed default credentials
- **Original severity:** Medium.
- **Root cause:** `WebShellWindow::toggleDeveloperMode` read test credentials/code with hardcoded fallback values (`dev_testing`, fixed 2FA code) and displayed them in a message box.
- **Fix:** Removed environment credential reads, hardcoded defaults, and credential display. Developer mode now shows only the current server origin and toggle instructions; test accounts must be entered through the normal login UI.
- **Files modified:** `cpp_frontend/src/ui/WebShellWindow.cpp`.
- **Verification:** Static regression assertions and successful full native build.

#### M-07 - Native classic RichText/Markdown injection
- **Original severity:** Medium.
- **Root cause:** Bot/other-user embed title/description and reply author/content were concatenated into RichText without escaping, and native Markdown links accepted arbitrary schemes (for example `javascript:`/`file:`) with `setOpenExternalLinks(true)`. The bare-URL linkifier could also operate inside generated anchor markup.
- **Fix:** Escape embed title/description and reply author/content with `toHtmlEscaped()`; native Markdown turns only explicit `http://`/`https://` URLs (without control characters, whitespace, quotes, or angle brackets) into anchors and leaves other schemes as inert text; bare-URL linkification skips generated anchors and treats trailing punctuation as plain text.
- **Files modified:** `cpp_frontend/src/ui/MessageWidget.cpp`, `cpp_frontend/src/utils/MarkdownRenderer.cpp`.
- **Verification:** Static regression assertions and successful classic/full native builds. No automated GUI rendering test was added/run; the full Web Shell client remains the supported client (classic has no E2EE DMs).

### Distribution plan and smoke-test update
- Added `WINDOWS_DISTRIBUTION_PLAN.md` covering server/client packaging, external secret provisioning, data/ACL directories, Windows service startup/shutdown, updates/rollback, backup/recovery, firewall/reverse-proxy topology, error reporting, supply-chain checks, and release gates. **No production EXE or installer was built or distributed.**
- Updated `python_backend/test_backend.py` to use `/auth/ws-ticket` plus `Sec-WebSocket-Protocol` and to expect legacy plaintext DMs to be rejected; it passed **28/28** against a temporary isolated server/database.
- Updated `README.md` testing/distribution guidance and added the EXE plan link.

### Modified/added files in this pass
- `cpp_frontend/src/network/ApiClient.h`, `cpp_frontend/src/network/ApiClient.cpp`
- `cpp_frontend/src/network/WebSocketClient.h`, `cpp_frontend/src/network/WebSocketClient.cpp`
- `cpp_frontend/src/ui/MainWindow.h`, `cpp_frontend/src/ui/MainWindow.cpp`
- `cpp_frontend/src/ui/WebShellWindow.cpp`, `cpp_frontend/src/ui/MessageWidget.cpp`
- `cpp_frontend/src/utils/Settings.h`, `cpp_frontend/src/utils/Settings.cpp` (new)
- `cpp_frontend/src/utils/MarkdownRenderer.cpp`, `cpp_frontend/CMakeLists.txt`
- `python_backend/app/routers/auth.py`, `python_backend/app/log_redaction.py`
- `python_backend/tests/test_security_regressions.py`, `python_backend/tests/test_secret_configuration.py`
- `python_backend/test_backend.py`
- `README.md`, `WINDOWS_DISTRIBUTION_PLAN.md` (new), `SECURITY_REMEDIATION_REPORT.md`, `PRODUCTION_READINESS_PLAN.md`

### Final validation results (this pass)
- `python -m compileall -q app tests` - passed.
- `pytest -q tests` - **65 passed**, 2 Passlib deprecation warnings, **81.93s** (new test: `test_native_client_tls_ws_ticket_dpapi_and_rich_text_controls`).
- `node tests/frontend_e2ee_logic_checks.mjs` - **FRONTEND_E2EE_LOGIC_OK**; `node --check web/app.js web/e2ee.js` - passed.
- Real Chrome suites against isolated temp server/DB and fresh profiles - `BROWSER_E2EE_E2E_OK`, `SIMULTANEOUS_E2EE_OK`, `BROWSER_SECURITY_UI_OK`; isolated server log scan found **0** `chatapp.v1.` ticket-subprotocol hits and **0** query-token hits.
- Isolated `test_backend.py` smoke - **28 passed, 0 failed**.
- `cpp_frontend/build_classic.bat` and `cpp_frontend/build.bat` - both **succeeded** with Qt 6.8.3/MSVC after the source changes.
- Live `chat.db` was inspected read-only only: size 4,968,448 bytes, `LastWriteTime` 2026-12-27 20:42:41, SHA-256 `FE15AC7CAC24F867A25B4B88CA6BF4E0F1C6932D1C5BDAB09FB51EB3776BAEB3`, `PRAGMA quick_check=ok`, `user_version=0`, 51 user tables, no `schema_migrations`/`auth_rate_limits`; not opened by any test and not modified. Private `.env` remains owner-only (current user + SYSTEM, inheritance disabled) and was not overwritten.

## Preserved Behavior and Data

- Existing E2EE suite and real-browser suites still pass: first-contact unverified peer devices remain sendable (TOFU), later new devices require explicit approval, key changes require explicit acceptance, and revoked devices remain permanently revoked.
- Existing encrypted conversations/messages and legacy plaintext history are preserved/readable; legacy plaintext DMs remain explicitly labelled non-E2EE.
- Real Olm/vodozemac engine and vendored `@kinsh/vodozemac-wasm@0.4.2` were preserved; no false XChaCha20-Poly1305 claim is made.
- During the earlier pass, no live `chat.db`, live accounts, live uploads, live backups, live secrets/SMTP credentials, or cutscene/password-reset data were modified, printed, or deleted; see the 2026-12-29 section for the subsequent private `.env` credential migration (values moved, not rotated, not reprinted; no live database touched).

## Remaining Limitations / Notes Before Any Future Deployment

1. **No deployment authorization:** Keep non-production status until explicit approval, reviewed live migration/rollback procedure, verified production-key backup/restore rehearsal on copies, and production secret management are complete.
2. **Credential remediation pending rotation/provisioning:** `run.bat` plaintext credentials were removed and SMTP settings moved to owner-only `.env` in the 2026-12-29 pass; the previously exposed SMTP app password must still be rotated after authorization. `CHATAPP_SECRET` was not present and was not generated/changed; supply the existing/approved strong secret before starting. Live `chat.db` is still unversioned/pre-v2, so startup remains fail-closed until an approved migration/backup rehearsal; no values were reprinted or rotated automatically here.
3. **No independent cryptographic/WASM audit:** E2EE protocol and vendored Wasm binary have regression coverage only; external audit scope/requirements are in `PRODUCTION_READINESS_PLAN.md` section 7.
4. **Multi-process revocation/rate limiting:** Authentication/verification abuse protection is now shared through the SQLite `auth_rate_limits` table across threads and worker processes sharing the file-backed database. In-memory WS connection registry, server-join throttle, E2EE one-time-key claim limiter, and AI cooldown remain per-process; cross-worker live socket revocation still relies on DB revalidation (≤15s idle). Multi-worker deployment still needs a shared broker for live socket/presence/broadcast (or single-worker deployment behind edge limits), and the shared SQLite limiter requires explicit version-2 migration before startup. It is not a substitute for an edge/Redis limiter for large multi-node or extreme-load deployments.
5. **Reverse-proxy log redaction:** Backend redaction installed, but proxy access logs must not record ticket subprotocol headers, Authorization, cookies, or sensitive query strings. Update external/native clients to ticket subprotocol transport.
6. **Trusted-proxy configuration:** Set `CHATAPP_TRUSTED_PROXIES` to exact proxy IPs/CIDRs and block direct backend access; otherwise forwarding headers are ignored and recorded IPs may be proxy/loopback or unavailable through raw TCP tunnels.
7. **Group DMs remain disabled:** No maintained Python MLS implementation is present; keep group direct messages blocked rather than silently weakening E2EE.
8. **Legacy plaintext DMs cannot be retroactively E2EE while preserving their plaintext:** They remain labelled non-E2EE.
9. **Backup key management:** Strong backup keys must be generated/stored externally; legacy unencrypted backups are preserved and require an explicit operator decision after verification.
10. **Native/classic client:** The classic C++/Qt client lacks E2EE DM support (plaintext DMs are rejected; use the full Web Shell/web client for E2EE DMs). The native source was updated for TLS verification, one-time WebSocket ticket authentication/reconnect, DPAPI-protected remembered-device tokens, header-based device-token transport, removal of displayed dev credentials, and native RichText escaping/link restrictions; both classic and full builds compile. Runtime C++ GUI/network integration, live DPAPI migration, and a C++ TLS-negative test were not executed in this pass. Previously installed native clients using old URL-token or unverified-TLS behavior must be upgraded before deployment.
11. **Authentication-limiter trade-offs:** The shared SQLite limiter permits bounded temporary cooldown denial by a deliberate attacker, does not eliminate the 200-vs-generic-409 registration existence distinction (auto-login preserved) or guarantee constant timing on all email paths, requires a file-backed SQLite database shared by workers, and cannot replace edge/Redis distributed limiting for large multi-node deployments. `CHATAPP_SHOW_2FA_CODES` must remain unset/0 in production. See H-09 and plan section 5.2.
12. **Live database migration not applied:** `chat.db` is still unversioned/pre-v2 and startup will continue to fail closed until an operator with explicit authorization runs the reviewed dry-run/apply procedure after the backup/restore rehearsal. The migration implementation and its actual-shape simulation were tested only against temporary databases; no live snapshot, schema change, account reset, password change, E2EE protocol change, or secret rotation was performed.
13. **Windows packaging not production-ready:** `WINDOWS_DISTRIBUTION_PLAN.md` documents the safe packaging approach, but no production EXE/installer was built or signed and several pre-packaging engineering items remain (environment-driven host/port/data paths, service wrapper and file logging/rotation, classic-client ship decision, signed clean-VM install/upgrade/rollback tests, owner rotation/provisioning and live migration approval). Do not distribute the current development `build/`, `build_classic/`, or `ChatAppClient.zip` artifacts as a production release.
