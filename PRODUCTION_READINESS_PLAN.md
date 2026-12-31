# ChatApp Production Readiness Plan and Audit

**Status: NOT PRODUCTION-READY — DO NOT DEPLOY, DO NOT RUN `apply_plan.py`, AND DO NOT MIGRATE LIVE DATA.**

This document records the production-readiness investigation, the isolated hardening and regression tests completed on 2026-12-28/29, and the work that must still be approved/completed before any live operation. The 2026-12-29 credential pass removed plaintext credentials from `run.bat` and moved existing SMTP settings unchanged into an owner-only private `.env` (not rotated or reprinted); legacy weak docs credentials were removed and historical dev log leaks redacted. No live database, account, upload, backup, SMTP value rotation, secret rotation, production deployment, or backup deletion was performed. All migration and backup tests used disposable temporary files only. The final 2026-12-29 native-client/distribution pass additionally hardened the C++/Qt client (TLS verification, one-time WebSocket ticket/reconnect, DPAPI remembered-device tokens, header-based device-token transport, RichText escaping, removal of displayed dev credentials), reran all isolated/browser suites, and added `WINDOWS_DISTRIBUTION_PLAN.md`; no production EXE/installer was built or distributed. See section 11.

## 1. Scope and decision gate

The previous security remediation addressed specific findings (C-01..C-03, H-01..H-08, M-01..M-05). This pass addressed operational/productization gaps without weakening existing E2EE behavior or touching live data.

| Workstream | This pass | Still required before live use |
|---|---|---|
| Schema migration safety | Explicit fail-closed startup verification + versioned additive migration CLI with dry-run, online-backup snapshot, transaction rollback, idempotency, restore-to-new-path; isolated tests | Operator-approved live maintenance window and migration runbook execution after a verified production-key backup rehearsal |
| Backup restoration rehearsal | Automated encrypted backup → decrypt → extract → integrity/data-preservation rehearsal on disposable copies; test passed | Actual rehearsal with the production backup key/policy on disposable copies, custody/off-site copy procedure, approved restore drill |
| Secret management | Removed built-in docs password and module-loader default key; docs/modules fail closed; removed launcher plaintext SMTP/docs credentials and moved SMTP settings unchanged to owner-only `.env` with strict loader/startup validation/Windows ACL helper; `.env.example`/`.gitignore` added; TLS/emailer/log redaction hardened; legacy log leaks redacted; 10 new tests | Rotate previously exposed SMTP app password; provision existing/approved `CHATAPP_SECRET`; prefer external secret store/service identity; complete runbook and external backup cleanup (section 10) |
| Multi-process revocation/rate limiting | Shared SQLite authentication-abuse limiter (`auth_rate_limits`, schema v2) implemented and tested across threads/processes for auth/verification routes; untrusted forwarding-header spoofing fixed in join throttle; server-observed IPs use explicit trusted-proxy configuration | Decide single-worker vs multi-worker deployment; implement shared pub/sub/connection routing for live sockets/presence/broadcast if multi-worker; move remaining per-process join/claim/AI limiters to shared storage or accept single-worker + edge limits; apply approved live schema v2 migration |
| WebSocket ticket logging | Tickets moved from URL query to `Sec-WebSocket-Protocol`; query tickets rejected; backend log-redaction filter added; web client and native C++/Qt client updated (fresh ticket per connect/reconnect); browser suites and isolated smoke test passed | Reverse-proxy logging policy review/redaction config; replace older installed clients that still use legacy URL/authentication behavior |
| CSP / public-IP conflict | Removed `api.ipify.org` calls and client-reported IP trust; `/users/me/client-ip` now ignores request bodies and records server-observed/trusted-proxy address only; CSP remains strict | Configure `CHATAPP_TRUSTED_PROXIES` for the actual proxy topology; privacy/operational review for raw TCP tunnels |
| E2EE / WASM audit | Documented exact algorithm/implementation and audit scope; preserved all prior E2EE decisions and tests | Independent cryptographic/protocol and vendored WASM supply-chain audit with findings resolved |

**Gate:** stop before any live migration or deployment. The remaining items in sections 2–7 are not satisfied by isolated tests alone.

## 2. Safe, reversible SQLite migration strategy

### 2.0 Actual database investigation (read-only; no changes applied)

The ChatApp SQLite database used by the application is `C:\Users\User\ChatApp\python_backend\chat.db` (observed 4,968,448 bytes). It was inspected with read-only SQLite queries only; no rows were printed/exported and the file was not modified.

- `PRAGMA quick_check = ok`; `PRAGMA user_version = 0`; `journal_mode = delete`.
- 51 user tables; no `schema_migrations` table; no `auth_rate_limits` table.
- All model tables/columns are present except `auth_rate_limits` (and CLI metadata `schema_migrations`).
- Two known legacy differences were identified: an extra `cutscenes.scheduled_at` column (preserved in place by migration, never dropped) and missing indexes `ix_channels_thread_root_id` / `ix_messages_bot_id` (created additively by the version-2 migration).
- **Root cause of startup `SchemaOutdatedError`:** the existing database is a supported unversioned pre-v2 schema; startup verification requires schema version 2 and therefore refuses to start without mutating it. The fix is the explicit migration procedure below, not automatic startup migration. **The actual database has not been migrated and the backend will continue to fail closed against it until the approved apply command is run.**

### 2.1 Implemented safeguards

Implemented in `python_backend/app/db_migrate.py` and wired into `python_backend/app/database.py`:

- **Fail-closed startup:** `init_db()` creates a schema only for a genuinely empty/new SQLite database. Any non-empty existing database is validated read-only against the SQLAlchemy metadata, migration history, types/constraints/indexes, and version 2; otherwise startup raises `SchemaOutdatedError` with remediation instructions and makes **no schema changes**.
- **No default target for migration CLI:** `python -m app.db_migrate` requires explicit `--db <path>` (except `--restore-backup --output`). It cannot silently default to the live `chat.db`.
- **Explicit dry run:** default CLI action (or explicit `--dry-run`) opens SQLite read-only and writes nothing (no locks, snapshots, journals, or schema changes). JSON reports missing tables/columns/indexes, preserved legacy extra columns, current/target schema version, and whether changes are pending.
- **Strict supported-legacy validation:** accepts unversioned legacy (`PRAGMA user_version=0`, no `schema_migrations`) and explicit version-1 history (`security_hardening_baseline` with matching `PRAGMA user_version=1`) only when core tables/columns match and differences are limited to explicitly allowlisted additive tables, `ADDITIVE_COLUMNS`, additive indexes, and the known `cutscenes.scheduled_at` extra column. Unknown tables/columns, incompatible types/PK/NOT NULL/index definitions, unknown or newer migration histories, inconsistent `schema_migrations` vs `PRAGMA user_version`, empty `schema_migrations`, and empty/foreign databases are rejected without guessing.
- **Partial migration detection:** `auth_rate_limits` present before version 2 is recorded; version 2 missing any model table, column, index, or the exact `auth_rate_limits` columns/types/defaults/PK/indexes/no-FK structure; and any metadata inconsistency are reported as partially migrated/incompatible and rejected without repair. A rejected apply rolls back and leaves the DB unchanged.
- **Versioned additive changes only:** `schema_migrations(version, name, applied_at, backup_sha256)` and SQLite `PRAGMA user_version` record the applied version. Current `SCHEMA_VERSION = 2` (`auth_abuse_protection`) adds `auth_rate_limits` (columns/types/PK/NOT NULL/defaults, `ix_auth_rate_limits_action`, `ix_auth_rate_limits_expires_at`) plus the two missing legacy additive indexes; unversioned legacy records version 2, version 1 preserves its version-1 row and adds version 2. Only explicitly allowlisted additive `CREATE TABLE`, `CREATE INDEX`, and `ADD COLUMN` operations are supported.
- **Pre-migration snapshot (complete and verified):** after validation, apply acquires a migration lock and a `BEGIN IMMEDIATE` write transaction before snapshotting, so no other writer can change the database during backup. It creates a consistent SQLite online-backup file in a private snapshot directory, verifies `PRAGMA quick_check`, compares table list/row counts and `PRAGMA user_version` against the source transaction, computes SHA-256, and records that hash before any DDL. Snapshots are never auto-deleted.
- **Transactional rollback:** all DDL, index creation, `schema_migrations` creation/insert, and `PRAGMA user_version=2` run inside the same explicit `BEGIN IMMEDIATE` transaction. Any failure rolls back every structural and metadata change and reports the retained snapshot path; a PID lock file prevents concurrent migrations.
- **Post-migration verification:** inside the transaction the tool re-runs full schema validation (must have no pending changes and no partial/unknown state), checks `PRAGMA quick_check`, and commits only on success. Re-running against a current database is a no-op and creates no extra snapshot.
- **Restore never overwrites:** `--restore-backup <snapshot> --output <new-path>` restores with SQLite's backup API to a **new** path, validates `PRAGMA quick_check`, and refuses if the output exists or is a symlink.
- **No destructive migrations:** drops, type rewrites, table rebuilds, and data deletion are intentionally unsupported and require a separate reviewed plan.

### 2.2 Isolated migration tests (all passed)

`python_backend/tests/test_production_readiness.py`:

- `test_migration_dry_run_apply_preserves_accounts_permissions_e2ee_and_legacy_history` — synthetic legacy schema with accounts, password hashes/token versions, server admin role, custom role permissions, legacy plaintext messages, E2EE devices/envelopes/ciphertext, attachments, cutscene template, and password-reset-state row. Verifies CLI dry-run leaves schema untouched, `--apply` creates a verified pre-migration snapshot, all rows/sentinels are byte-for-byte unchanged, schema/version is current (including `auth_rate_limits`), and a second apply is an idempotent no-op.
- `test_migration_failure_rolls_back_and_snapshot_restore_refuses_overwrite` — injects a fault after the first DDL operation; confirms full schema/row rollback, retained valid snapshot, restore to a new path, and refusal (CLI and function) to overwrite an existing file.
- `test_startup_fails_closed_on_outdated_schema_without_modifying_it` — confirms startup verification rejects the legacy database without altering it, while a fresh database initializes and verifies successfully.
- `test_auth_abuse_protection.py::test_schema_v1_to_v2_migration_adds_shared_limiter_and_preserves_data` — starts from a version-1 schema without `auth_rate_limits`, confirms dry-run reports target version 2 and the missing table, `--apply` snapshots and creates the table, preserves a user row sentinel, records versions `[1, 2]`, sets `PRAGMA user_version=2`, and a repeat apply is a no-op with no extra snapshot.

`python_backend/tests/test_database_migration.py` (6 new tests; all use temporary SQLite databases only):

- `test_unversioned_realistic_legacy_dry_run_is_read_only_and_reports_plan` — builds the actual-like unversioned schema (51 tables, no `auth_rate_limits`/`schema_migrations`, extra `cutscenes.scheduled_at`, missing legacy indexes) with representative accounts/passwords/permissions/messages/E2EE/settings data; verifies API/CLI dry-run planning is byte-for-byte read-only, creates no backups/locks, and reports the exact missing table/indexes and preserved extra column.
- `test_unversioned_realistic_legacy_apply_builds_v2_table_preserves_all_rows_and_backup` — applies migration; verifies verified snapshot equals all pre-migration table rows and has no v2 artifacts; byte-for-byte preservation of every pre-existing row across every existing table (including password hashes, token versions, permissions, plaintext, E2EE records, settings, extra `scheduled_at`); exact `auth_rate_limits` column/type/NOT NULL/PK/default/index/FK structure; created legacy indexes; shared limiter write/clear against migrated table; startup verification without mutation; idempotent second apply/dry-run with no extra snapshot.
- `test_explicit_cli_apply_migrates_legacy_copy_and_reports_backup` — explicit `--apply --backup-dir` CLI on a legacy copy, JSON backup path/SHA-256 validation, full row preservation, and startup verification.
- `test_partially_migrated_databases_are_detected_and_rejected` — partial `auth_rate_limits` on unversioned legacy, v2 missing table/index, and v2 wrong NOT NULL constraint; dry-run/apply/startup reject with no repair, no backup, no lock, and unchanged rows.
- `test_unknown_incompatible_and_inconsistent_schemas_are_rejected` — foreign/random table, unknown extra column, missing core column, missing core table, newer schema version 3, metadata/`user_version` mismatch, empty `schema_migrations`, missing history with nonzero `user_version`, and same-name wrong-column index all rejected unchanged.
- `test_backup_failure_stale_lock_and_fault_rollback_leave_database_unchanged` — backup path blocked by a regular file, stale migration lock, injected fault after first DDL (complete rollback including metadata/schema, snapshot retained), and restore rehearsal to a new path with overwrite refusal.

### 2.3 Live migration runbook (NOT EXECUTED — requires approval)

Do not run these against live data until the decision gate and section 3 rehearsal are approved. Use placeholders substituted by the operator; do not put secrets on the command line or in logs. The identified actual database path is `C:\Users\User\ChatApp\python_backend\chat.db`; it has **not** been migrated.

Preconditions:

1. Written maintenance approval and a stop-the-world window; stop the live ChatApp/uvicorn process so no writer is active. Do not run `apply_plan.py`.
2. Provision runtime secrets through the approved external injection method (section 4). Confirm disk space and private permissions on `<PRIVATE_SNAPSHOT_DIR>`.
3. Rehearse the exact commands below against a **copy** of the production database first, and verify the old application version can still read the pre-migration snapshot.
4. Confirm current production backups are present, encrypted, and readable; preserve all existing `chat.db.bak-*` and legacy archives.

Dry run (read-only, separate from apply; safe to run before approval):

```powershell
cd C:\Users\User\ChatApp\python_backend
.\venv\Scripts\python.exe -m app.db_migrate --db <DB_PATH> --dry-run
```

For the currently identified `chat.db`, the expected dry-run result is `schema_version_before: null`, `schema_state: "unversioned_legacy"`, `missing_tables: ["auth_rate_limits"]`, `missing_columns: []`, `missing_indexes: ["channels.ix_channels_thread_root_id", "messages.ix_messages_bot_id"]`, `preserved_extra_columns: ["cutscenes.scheduled_at"]`, and `has_changes: true`. Any unknown drift or partial-migration error means stop and investigate; do not edit the schema manually. Do not apply to live data until the gate, rehearsal, and rollback ownership are approved. Apply only after review (stop all writers first):

```powershell
.\venv\Scripts\python.exe -m app.db_migrate --db <DB_PATH> --apply --backup-dir <PRIVATE_SNAPSHOT_DIR>
```

Apply takes a migration lock and `BEGIN IMMEDIATE` transaction, creates and verifies the complete pre-migration snapshot (quick_check, row counts, `user_version`, SHA-256), applies only allowlisted additive table/columns/indexes and version metadata, re-verifies the full v2 schema and quick_check in the same transaction, and reports the snapshot path plus SHA-256. If any step fails it rolls everything back and reports the retained snapshot. Record the reported snapshot path and SHA-256, and copy the snapshot to protected off-host storage per policy. Confirm the second read-only run reports `has_changes: false`, `schema_version_before: 2`, and no pending changes:

```powershell
.\venv\Scripts\python.exe -m app.db_migrate --db <DB_PATH> --dry-run
```

Then start the new application version only after verification. Check `/health`, login/session behavior, preserved accounts/roles, E2EE directories/envelopes, legacy plaintext messages, uploads, password-reset/cutscene data, and logs for errors/secrets.

Rollback (if migration or smoke checks fail; destructive cutover only with explicit approval):

```powershell
# Stop the application first. Restore the snapshot to a NEW path; never overwrite in place.
.\venv\Scripts\python.exe -m app.db_migrate --restore-backup <PRIVATE_SNAPSHOT_PATH> --output <NEW_RESTORE_DB_PATH>
```

Validate the restored new file (`PRAGMA quick_check`, sentinel/account/E2EE/legacy counts and a copy of uploads) before any operator-approved atomic swap. Retain the failed/post-migration database and snapshots for forensics; never delete them as part of rollback. Restore the previous application files if the app version was also changed.

Known boundaries: additive-only; no automatic handling of destructive schema changes; SQLite single-writer/backup-window operations; test suite covers isolated SQLite only, not live Windows file locking/AV/network filesystem behavior.

## 3. Backup restoration rehearsal

### 3.1 Automated rehearsal completed on disposable copies

`test_backup_restore_rehearsal_preserves_accounts_permissions_e2ee_and_legacy_history` in `python_backend/tests/test_production_readiness.py`:

1. Creates a temporary source database with accounts/password hashes/token versions, server admin membership, custom role permissions, legacy plaintext DM, encrypted DM with E2EE device/envelope/ciphertext, attachment row, cutscene template, password-reset state, and an auth session; creates a temporary upload file and records source rows/file hashes.
2. Runs `backup_chatapp.py --db <temp> --uploads <temp> --out <temp> --quiet` using a disposable strong `CHATAPP_BACKUP_KEY`; confirms one encrypted `.zip.enc` is produced and the source DB hash is unchanged.
3. Decrypts with `--decrypt` to a new temp path; verifies ZIP CRC integrity, authenticated manifest (`format=2`, encrypted), safe member extraction into a new temporary directory, restored DB `PRAGMA quick_check`, upload bytes, and all preserved rows/relationships/canaries.
4. Runs the migration dry-run on the restored database and confirms it already matches the current schema (`has_changes=false`, no unknown drift).

Result: **PASSED** in the isolated backend suite. No production backup was created, decrypted, restored, moved, or deleted.

### 3.2 Operator rehearsal and restore policy (NOT EXECUTED on live)

Before live migration/deployment, perform a documented rehearsal with the production backup key/policy using disposable copies only:

- Create a fresh encrypted backup from a disposable snapshot or read-only copy using the approved key supplied through an external secret mechanism; never log the key or passphrase.
- Decrypt to an isolated directory, verify archive authentication/CRC, `PRAGMA quick_check`, and compare representative accounts, roles/permissions, E2EE devices/envelopes, legacy plaintext, attachments/uploads, password-reset/cutscene data.
- Keep backup keys separately from archives (offline/secret manager; restrict ACLs); maintain `backup_chatapp.py` encryption and legacy `.zip` preservation behavior. Do not automatically delete legacy unencrypted backups; archive/remove only after explicit approval and validation.
- Ensure the real restore procedure restores to a new path and requires a stop-the-world cutover. Preserve the failed/current database and snapshots. Restore is a production operation and was not performed here.

## 4. Production secret management

No secret values are recorded here. As of the 2026-12-29 hardening pass, `python_backend/run.bat` contains **no plaintext credentials**. Existing SMTP settings were moved unchanged (not rotated) into private owner-only `python_backend/.env`, loaded by `app/config.py`/`app/env_loader.py` (or an explicit `CHATAPP_ENV_FILE`); root `.gitignore` excludes `.env` and secret/private runtime files, and `python_backend/.env.example` contains placeholders only. The old SMTP app password was stored in plaintext and is therefore **potentially compromised** until manually rotated; `CHATAPP_SECRET` was not present and was intentionally not generated/rotated. See section 10 for the isolation/ACL/rotation/Git details and remaining blockers.

Required policy before deployment:

| Setting/secret | Requirement |
|---|---|
| `CHATAPP_SECRET` | External cryptographically random value ≥32 chars, never a known/default value; stable key material for JWTs/keyed hashes, including HMAC keys for opaque auth rate-limit bucket IDs (rotation resets active limiter counters). Rotate only under an approved session-invalidation/cutover plan. Inject from OS service environment/secret manager, not source. |
| `CHATAPP_E2EE_DIRECTORY_KEY` (or stable secret-derived key) | Treat as critical server directory signing key; provision/stabilize and back up under custody. Changing it changes the server directory identity clients pin; plan any rotation with explicit client review. |
| `CHATAPP_SMTP_HOST/PORT/USER/PASSWORD/FROM` | Moved from `run.bat` into owner-only private `.env` (or OS/service environment/secret manager); all-or-nothing validated at startup; STARTTLS or implicit TLS (port 465) with certificate/hostname verification required. Rotate the previously exposed SMTP app password under explicit authorization; never print/log/commit or pass on command lines. |
| `CHATAPP_BACKUP_KEY` or `--key-file` | Strong backup passphrase/key stored separately from encrypted archives; use restricted ACL/offline custody; not in launcher/source/logs. Rotation/re-encryption is an operator procedure preserving old keys until archives are retired. |
| `CHATAPP_DOCS_USER` / `CHATAPP_DOCS_PASSWORD` | Docs disabled (404) unless password is explicitly strong (≥16 chars and not known/default/placeholder). Legacy default docs credentials were removed from the launcher, private `.env`, and bot README in the 2026-12-29 pass; set a unique strong value only if docs are actually needed under TLS/access control. |
| `CHATAPP_MODULE_KEY` | Must be an explicit strong value (≥16 chars, not known/default). Unset/weak means **no modules load**. Review/remove or fix `modules/first.py` (contains blocking `input()`) and review other modules before enabling; restrict modules directory ACL to trusted operators. |
| `CHATAPP_SUPERADMINS` | Explicit comma-separated trusted usernames only; no built-in superadmin. Review least privilege and existing historical accounts separately. |
| `CHATAPP_SHOW_2FA_CODES` | Must be unset/0 in production; test-only. |
| `CHATAPP_TRUSTED_PROXIES` | Explicit comma-separated IP/CIDR list for reverse proxies whose forwarding headers are trusted; never wildcard (`*` ignored), keep ACL/firewall so clients cannot reach the app directly as a trusted peer. Unset means only direct peer address is recorded. |
| `CHATAPP_CORS_ORIGINS` | Only explicit trusted origins; default same-origin. |
| TLS / proxy | Terminate TLS at a trusted proxy; force HTTPS/WSS; do not expose uvicorn HTTP directly; configure equivalent proxy log redaction (section 6). |

Implementation requirements:

- Keep all launcher credentials out of `run.bat`/source. The local private `.env` path is supported with owner-only Windows ACL via `scripts/protect_secret.ps1`; for production prefer OS-protected service environment or a secret manager/DPAPI-protected deployment mechanism. If a bootstrap script is unavoidable, it must fetch secrets at runtime from the secret store, avoid echo/cmdline exposure, and tightly restrict ACLs.
- Keep secrets out of backups of source, shell history, process listings, CI logs, diagnostic dumps, and HTTP logs. Rotate any credential that has been exposed or stored in plaintext only after explicit authorization and a coordinated deployment plan (see section 10.2).
- Separate duties/access for DB, uploads, backups, encryption keys, and SMTP; document emergency key recovery and revocation owners.

## 5. Multi-process session revocation and rate-limiting investigation

### 5.1 Session revocation findings

- **HTTP requests:** each authenticated request calls DB-backed session validation (`AuthSession`, `RefreshToken`, token version/deactivation); HTTP revocation is shared-DB immediate across processes.
- **WebSocket handshake:** ticket consumption, expiry/session checks, and `AuthSession` validation read the shared DB; a revoked session cannot open a new ticket/socket.
- **WebSocket open sockets:** each incoming frame calls `session_still_valid()`; an idle socket also revalidates on a **15-second** receive timeout. A revocation written by another worker is therefore observed within ~15 seconds idle, or on the next frame.
- **Same-process revocation:** `ws_manager.close_session`/`close_user` immediately closes locally tracked sockets for the session/user. **This connection registry is in-memory and process-local.**
- **Cross-process consequence:** a logout/revocation handled by worker A does not instantly push-close a live socket held by worker B; worker B closes it on its next frame or ≤15s idle timeout if no other path closes it. Presence and broadcast routing are also process-local, so multiple uvicorn workers need a shared pub/sub/connection-routing design (for example Redis + a shared presence/connection registry) or must otherwise remain a single worker. No multi-process broker was implemented or tested in this pass.

### 5.2 Rate limiting findings

**Implemented shared authentication-abuse limiter (schema v2):**

- `python_backend/app/auth_abuse.py` stores auth/verification throttles in the shared SQLite table `auth_rate_limits` (model `AuthRateLimit`). Mutations run in short `BEGIN IMMEDIATE` transactions with a 15s busy timeout, so attempt reservation is atomic across threads and worker processes sharing the same file-backed database. Attempts are reserved before expensive password/code verification; currently blocked requests and threshold-triggering requests consume nothing from non-triggering buckets. No permanent account lock column or manual unlock path exists; progressive strikes decay after 24h. Table rows expire automatically; a best-effort 50k cap deletes stale/unblocked rows but never evicts currently blocked rows.
- Bucket IDs are HMAC-SHA256 hashes (keyed from `CHATAPP_SECRET`) of action/scope/subject; the table stores only opaque IDs, action/scope labels, counters, timestamps, and cooldowns—never raw usernames, emails, codes, or IP addresses. Client address extraction uses the trusted-proxy-aware `ip_utils.extract_ips` path (requires correct `CHATAPP_TRUSTED_PROXIES` and blocked direct backend access).
- **Protected routes/buckets:**
  - Login: `POST /auth/login` (account+IP pair 5/15m with tiers 30s/2m/10m/30m/1h; account 20/60m with tiers 60s/5m/15m; IP 50/15m with 300s/900s), `POST /auth/login/code` (IP 10/15m; normalized code-secret 5/15m).
  - Registration: `POST /auth/register` (IP 10/10m reset-on-success false; normalized username/email 8/30m each). Email is NFKC+casefold normalized for storage/lookup; username/email conflicts are generic and case-insensitive.
  - Email verification/resend: `/auth/login/email/verify`, `/auth/login/email/resend`, `/users/me/2fa/email/start`, `/users/me/2fa/email/verify` (pair 5/15m, account 12/60m, IP 40/15m for verification; resend pair 3/15m, account 5/60m, IP 10/15m).
  - 2FA/TOTP/backup codes: `/auth/login/2fa`, `/users/me/2fa/enable`, `/users/me/2fa/disable`, `/auth/sudo/verify` (pair 5/15m, account 12–15/60m, IP 40/15m); login 2FA/verification successes clear reset-on-success buckets.
  - Password reset: `/auth/password/forgot` (pair 3/15m, account 5/60m, IP 10/15m) and `/auth/password/reset` (pair 5/15m, account 15/60m, IP 40/15m); known/unknown/expired/wrong cases share generic errors; successful reset still revokes sessions.
  - Secret-word/current-password re-confirmation: no dedicated secret-word endpoint exists; equivalents `/users/me/password`, `DELETE /users/me`, `/auth/sudo/verify`, and `/auth/sudo/start` use the secret-word buckets (pair 5/15m, account 15/60m, IP 40/15m) and generic failures.
  - New-device verification: no server-side approval endpoint exists; `/e2ee/devices` registration/key-change is protected with pair 12/15m, account 20/60m, IP 60/15m and counts successful registrations (`reset_on_success=False`) to stop key-change spam.
  - Reactivation: `/auth/reactivate/start` and `/verify` protected with pair 5/15m, account 20/60m, IP 30/15m; deactivated login/refresh responses are generic.
- **Enumeration/error hardening:** shared generic constants in `auth_abuse.py` (`GENERIC_RATE_LIMIT`, `GENERIC_LOGIN_ERROR`, `GENERIC_REGISTRATION_ERROR`, `GENERIC_ACCOUNT_UPDATE_ERROR`, `GENERIC_VERIFICATION_ERROR`, `GENERIC_RESET_ERROR`, `GENERIC_CURRENT_PASSWORD_ERROR`); unknown login verifies a dummy Argon2 hash; non-issuing password-forgot paths (unknown/deactivated/recently-issued email) perform a dummy Argon2 hash; registration hashes before conflict checks; deactivated login returns the generic 401; repeated code/expired/locked/wrong errors are unified; account update conflicts are generic. Limiter responses are HTTP 429 with generic detail and `Retry-After`.
- **Schema/migration:** `SCHEMA_VERSION = 2` (`auth_abuse_protection`) adds `auth_rate_limits` (with action/expires indexes, PK/NOT NULL/defaults) plus missing legacy additive indexes via explicit allowlisted operations; the actual `chat.db` remains unversioned and **has not** been migrated. Startup is read-only/fail-closed until an approved v2 migration is reviewed/applied. Isolated tests cover the actual-like unversioned legacy shape, version-1→2, full-table data preservation, snapshot verification, rollback, partial/incompatible rejection, idempotency, and startup verification.
- **Test evidence:** 16 new tests in `python_backend/tests/test_auth_abuse_protection.py` cover progressive tiers/strike decay/success reset, 14 concurrent threads against one threshold, four worker subprocesses rotating IPs against the shared account bucket, login casing/IP rotation/account lock, login-code normalized-secret/cross-IP throttling and valid recovery, registration normalization/conflicts/flood, forgot/reset generic and shared limits, recovery session revocation, email/TOTP/backup 2FA and resend, enable/disable, secret-word/sudo limits, E2EE new-device cross-IP limits, deactivated/reactivation flow, and v1→v2 migration. Six additional migration regression tests are in `tests/test_database_migration.py`. `tests/conftest.py` clears limiter rows between tests. Full backend result: 54 passed in 75.05s.
- **Remaining auth-limiter limitations / production work:**
  - Targeted denial-of-service is still possible within bounded temporary cooldowns (attacker intentionally fills a victim account/IP bucket); no permanent attacker-triggered lock exists. Add edge rate limits/alerting and monitor 429 patterns.
  - Registering an existing username/email still returns 409 versus 200 success because registration auto-logs-in and preserves existing UI behavior; error detail is generic, not a perfect existence oracle removal.
  - Response bodies are generic and non-issuing forgot paths perform dummy Argon2 work, but timing is not guaranteed constant across SMTP/email delivery and resend paths; `CHATAPP_SHOW_2FA_CODES` must remain unset/0 in production.
  - SQLite `BEGIN IMMEDIATE` is suitable for a single-node/shared-file SQLite deployment only; it is not a Redis/multi-host limiter, and extreme distributed attacks can contend on SQLite writes. If moving to multi-node/Redis, replace/back the limiter with an atomic Redis/Lua or edge limiter while preserving these buckets/tests.
  - No load/soak/observability dashboard or live alerting has been run; no live DB migration or Internet-facing deployment was done.

**Remaining process-local/in-memory limiters (unchanged by H-09):**

- `servers._JOIN_RECENT` (anti-raid new-server-join throttle) is an in-memory per-process map protected by a process lock. Its client-address derivation uses trusted-proxy-aware `extract_ips` logic so direct clients cannot spoof headers, but it remains per-process only, so N workers each allow up to the configured limit.
- `e2ee._claim_events` (one-time-key claim limiter) is process-local/in-memory and resets on restart; N workers multiply the effective limit.
- `ws_handlers._AI_LAST_ASK` AI cooldown is process-local; existing channel slowmode/automod policies are separate feature checks.
- Existing persisted `otp_sent_at`/reset cooldowns were retained; the shared limiter adds cross-IP/account/IP progressive buckets on top.

**Deployment implication:** keep the backend single-node/single-writer SQLite with reverse-proxy edge controls unless a shared broker/Redis limiter and multi-process socket/presence/broadcast design are implemented and reviewed. Never expose the backend directly; configure `CHATAPP_TRUSTED_PROXIES` accurately so limiter buckets use the real client address and cannot be spoofed/collapsed.

## 6. WebSocket ticket transport, redaction, CSP, and public IP

- **Implemented transport:** `POST /api/v1/auth/ws-ticket` still issues a short-lived single-use opaque ticket, but the web client now opens `/ws` with WebSocket subprotocol `chatapp.v1.<ticket>` in `Sec-WebSocket-Protocol` rather than `?ticket=` in the URL. The server reads exactly one matching subprotocol, echoes it on acceptance, and rejects tickets supplied only in the query string (and `/ws?token=` remains rejected). `app/ws_manager.py` accepts with the negotiated subprotocol.
- **Logging defense:** `app/log_redaction.py` installs `SensitiveLogFilter` in lifespan for root/uvicorn/library loggers/handlers; it redacts query secrets (`ticket`, `token`, `access_token`, `refresh_token`, `code`, etc.), Authorization Basic/Bearer values, JSON secret fields, and `chatapp.v1.<ticket>` patterns. Regression test covers formatted uvicorn-style records.
- **Operator action:** configure reverse proxies not to log `Sec-WebSocket-Protocol`, Authorization/Cookie headers, or query strings/request bodies containing credentials; apply equivalent redaction in any access-log pipeline. The web app, README, browser E2EE harnesses, and native C++/Qt client now use the ticket subprotocol; previously installed native clients using old URL/authentication behavior must be upgraded before deployment. Log redaction additionally covers `current_token`, `device_token`, `trusted_token`, and `temp_token` after the native device-list token moved to the `X-ChatApp-Device-Token` header (legacy query fallback remains for older clients).
- **CSP/public IP:** removed `reportPublicIp()` and all `api.ipify.org`/`api6`/`api64` calls from `web/app.js`; the strict CSP (`connect-src 'self' ws: wss:`) no longer conflicts with an IP-lookup request. `/users/me/client-ip` retains its legacy route name but ignores request bodies and records only the server-observed address. `app/ip_utils.py` trusts forwarding headers only when the direct peer matches explicit `CHATAPP_TRUSTED_PROXIES`; XFF is walked right-to-left skipping trusted proxy hops. With no trusted proxies, direct peer IP is recorded if valid. Raw TCP tunnels that connect from loopback without forwarding headers may record loopback/no IP until the operator configures a trusted proxy that sets headers.
- **Client assets:** updated `app.js` cache-busting query to v=45, service-worker cache to `chatapp-shell-v50`, recomputed SRI/SHA-256 pins. Current pins: `web/e2ee.js` `987614e6ede254f20b63a9f9312225804119238d7b3568179a5d68ded8032b27`; `web/app.js` `951dc8eb3bd552f95697ec9d1359e029cdc52f7749c8534e1194211bb8e7715d`; vendored vodozemac JS `b090772de9301f819fc3f701a2ee64ba87dfe938d889ba73cab18383fd3770c8`; WASM `b05699476752705a95100a9c54874be89b636bd361497b524b798944b401ba12`.

## 7. E2EE cryptographic and vendored WASM audit requirements

Current implementation facts: real Olm via vendored `@kinsh/vodozemac-wasm@0.4.2` (`vodozemac` WASM); X25519/Ed25519/HKDF-SHA256; Olm message AEAD is AES-256-CBC + HMAC-SHA256, **not XChaCha20-Poly1305**; TOFU first-contact sendability remains, new devices require explicit approval, key changes require explicit acceptance, revocation is terminal/tombstoned, directory is signed/revisioned, SRI/SHA-256 pins enforced, group DMs disabled, legacy plaintext remains non-E2EE. No claim of production readiness or independent audit is made.

Before production E2EE use, commission and complete an independent review with documented scope/rules/findings disposition:

1. **Protocol/key model:** verify Ed25519 device-signature binding to Olm identity keys, canonical signed payloads byte parity between `app/e2ee.py` and `web/e2ee.js`, prekey/fallback signatures and claims, envelope validation/replay/duplicate/stale-device checks, sender-device binding, session/OTK atomicity and transaction race behavior.
2. **Directory/trust UX:** server Ed25519 directory signing, client pinning, revision/rollback/conflicting-revision handling, TOFU first-contact limits, pending new-device approval, key-change acceptance, terminal revocation/resurrection prevention, multi-device behavior, first-contact MITM/key-transparency gaps.
3. **Olm usage and storage:** prekey/normal session transitions, simultaneous initiation convergence, out-of-order message keys, max sessions, fallback reuse/OTK draining, failed-decrypt handling, local IndexedDB vault AES-GCM-256 non-extractable key model, cache TTL/bindings/limits, browser origin/XSS threat model under strict CSP/SRI.
4. **WASM/JS supply chain:** verify provenance of the fork `@kinsh/vodozemac-wasm@0.4.2` and its Rust `vodozemac` version, reproducible/independent build comparison against the pinned JS/WASM SHA-256 hashes above, review JS glue for hidden network/storage/eval behavior, dependency/license/vulnerability review, origin isolation, CSP compatibility, and whether planned WebAssembly/JS memory zeroization assumptions hold. Re-run pin/SRI/browser suites after any vendored asset update.
5. **Operational E2EE:** confirm server/API/SQLite/backups/logs contain no DM plaintext beyond legacy rows, push/notification/title text stays generic, envelope cleanup on delete/purge, session/device revocation propagation, and backup restore preserves encrypted history/envelopes without leaking keys. Document migration/rollback compatibility with the protected `net_fix` password-reset row, cutscene data, legacy plaintext DMs, and current accounts.
6. **Acceptance:** record auditor scope/rules and tooling, triage all High/Critical and material findings, fix/retest, update `E2EE_SECURITY.md` and this plan, and preserve the no-XChaCha20 claim and group-DM-blocked behavior. MLS/group E2EE remains unimplemented/disabled until a maintained RFC 9420 implementation is separately reviewed.

## 8. Final isolated validation and modified files (prior hardening pass)

Final isolated validation results (2026-12-28/29):

- Prior hardening pass backend: `python -m compileall -q app tests` passed; `.venv\Scripts\python.exe -m pytest -q tests` → **54 passed**, 2 Passlib deprecation warnings in 75.05s (32 prior including production-readiness + 16 authentication-abuse + 6 new database migration tests). Latest credential-pass result is in section 10.4: **64 passed** in 92.31s.
- Frontend: `node tests/frontend_e2ee_logic_checks.mjs` → `FRONTEND_E2EE_LOGIC_OK`; `node --check web/app.js` and `node --check web/e2ee.js` passed.
- Real browsers against fresh isolated temp DB/server/profiles: `BROWSER_E2EE_E2E_OK`, `SIMULTANEOUS_E2EE_OK`, `BROWSER_SECURITY_UI_OK`; isolated server log checked by suite for no ticket subprotocol/query leak and no module loaded without key. Temporary server, seven Chrome profiles, and database were stopped/removed afterward.
- No live database was opened/migrated; `db_migrate` and limiter concurrency/migration tests used isolated temporary SQLite files only.

Files modified/added in this pass:

- `python_backend/app/db_migrate.py` (new migration CLI/library; read-only dry-run, strict legacy/partial validation, verified snapshot, transactional apply/rollback, restore; schema version 2 adds `auth_rate_limits` and legacy additive indexes)
- `python_backend/app/database.py` (fail-closed startup)
- `python_backend/app/ip_utils.py` (server-observed/trusted-proxy IP logic)
- `python_backend/app/auth_abuse.py` (new shared progressive auth-abuse limiter)
- `python_backend/app/models.py` (adds `AuthRateLimit`)
- `python_backend/app/routers/auth.py` (auth limiter integration/generic responses/normalization)
- `python_backend/app/routers/users.py` (limiter integration, normalized email/username conflicts, generic details)
- `python_backend/app/routers/e2ee.py` (new-device registration limiter)
- `python_backend/app/password_reset.py`, `python_backend/app/twofa_email.py` (generic verification failures)
- `python_backend/app/routers/servers.py` (join throttle uses trusted client-address logic)
- `python_backend/app/log_redaction.py` (new log filter)
- `python_backend/app/ws_manager.py` (subprotocol acceptance)
- `python_backend/app/main.py` (log filter lifespan, subprotocol ticket endpoint)
- `python_backend/app/config.py` (docs password fail-closed)
- `python_backend/app/module_loader.py` (explicit strong module key; no default)
- `python_backend/web/app.js` (removed ipify/client IP report; WS subprotocol)
- `python_backend/web/index.html` (app.js v45 + recomputed SRI)
- `python_backend/web/sw.js` (cache v50)
- `python_backend/tests/conftest.py` (new limiter-table test isolation)
- `python_backend/tests/test_auth_abuse_protection.py` (new 16-test auth-abuse suite)
- `python_backend/tests/test_database_migration.py` (new 6-test migration regression suite)
- `python_backend/tests/test_production_readiness.py` (updated migration coverage for v2 table)
- `python_backend/tests/test_e2ee_security.py` (subprotocol WebSocket helper)
- `python_backend/tests/test_security_regressions.py` (subprotocol assertions/query rejection, cache v50)
- `SECURITY_REMEDIATION_REPORT.md`
- `PRODUCTION_READINESS_PLAN.md` (this file)
- `E2EE_SECURITY.md` (updated migration/audit/multi-tab/revocation notes)
- `README.md` (updated WebSocket/docs notes)

No live database, account, permission, conversation/message, upload, backup, SMTP credential, secret, or cutscene file was modified; no production migration, deployment, secret rotation, upload deletion, backup deletion, or `apply_plan.py` execution was performed.

## 9. Explicit stop conditions

Do not proceed to live migration/deployment until an authorized operator confirms:

1. Approved maintenance window, production backup/key-key custody rehearsal, live migration dry-run review, and rollback/restore ownership.
2. Launcher plaintext credentials have been removed (2026-12-29 pass); the owner-only `.env`/service-secret injection path is in place, but the previously exposed SMTP app password must be rotated with approval and `CHATAPP_SECRET` must be provisioned with the existing/approved strong value; docs/module/backup/admin secrets are provisioned per section 4 and section 10.
3. Multi-worker vs single-worker topology is decided. Authentication-abuse throttling is implemented in the shared SQLite table for workers sharing one file-backed database, but live socket revocation propagation, presence/broadcast routing, and the server-join/E2EE-claim/AI process-local limiters still require a shared broker for multi-worker operation; otherwise deploy single worker/node behind a TLS reverse proxy with edge rate limiting and documented limits. The live database must first be migrated to schema version 2 (`auth_rate_limits`) using the approved explicit dry-run/snapshot/apply procedure; no live migration has been run.
4. Reverse-proxy access logging/redaction and `CHATAPP_TRUSTED_PROXIES` match the real network topology; direct backend exposure is blocked.
5. Independent E2EE/WASM audit has completed and material findings are resolved and retested.
6. Final post-deploy smoke checks verify preserved accounts, permissions, encrypted conversations/envelopes, legacy plaintext history, uploads, cutscene data, and pending password-reset state, with all pre-migration snapshots/backups retained.
7. Before any Windows EXE/installer release, the packaging gates in `WINDOWS_DISTRIBUTION_PLAN.md` are satisfied and approved; no development `build/`, `build_classic/`, or `ChatAppClient.zip` artifact is distributed as a production release.

## 10. Credential and environment configuration hardening (2026-12-29)

### 10.1 Implemented controls and Windows setup

- **Launcher:** `python_backend/run.bat` no longer contains SMTP/docs credential assignments or comments; no secret is passed on the command line. It creates/activates the venv, runs `scripts/protect_secret.ps1` against `.env` (fail closed), validates configuration, then starts uvicorn. Public/LAN proxy behavior is preserved.
- **Private `.env`:** `python_backend/.env` holds the moved existing SMTP settings with owner-only Windows ACL (inheritance disabled; only current user and `SYSTEM`, applied/verified with `Get-Acl`), and is ignored by root `.gitignore`. Existing SMTP values were moved, not rotated or printed. Legacy weak docs credentials were removed because config already disabled docs. `CHATAPP_SECRET` was not generated or changed; it must be supplied by the operator as noted below.
- **Safe loader:** `app/env_loader.py` parses UTF-8 `.env` without shell execution/interpolation, supports quotes/comments/`export`, rejects malformed lines/control chars/oversized files, and emits only filename/line errors. `app/config.py` loads `.env` (or explicit `CHATAPP_ENV_FILE`) before configuration; existing process env wins. `CHATAPP_SECRET` fails closed if missing, short, known/weak, or placeholder. SMTP settings are all-or-nothing and validated (host/user/password together, port 1–65535, control chars/placeholders rejected, `CHATAPP_SMTP_SECURITY` only `starttls`/`ssl`, auto `ssl` for port 465 otherwise `starttls`). `validate_runtime_config()` is called at FastAPI startup.
- **Email/TLS/redaction:** `app/emailer.py` never logs/prints emailed codes; uses `ssl.create_default_context()` with `check_hostname=True` and `verify_mode=ssl.CERT_REQUIRED` for both STARTTLS and implicit TLS; sanitizes exceptions with configured secrets/username/password/recipient/code plus generic password/URL/Authorization/token patterns. `app/log_redaction.py` registers exact configured secrets, scrubs credential key-value/JSON/URL userinfo/Authorization/ticket patterns, and sanitizes formatted exception tracebacks. Email verification, 2FA/OTP login, and password-recovery behavior are preserved; only explicit test-only `CHATAPP_SHOW_2FA_CODES` remains for isolated tests and must stay off in production.
- **Example/ignore/helper/docs:** `.env.example` contains placeholders only; root `.gitignore` excludes env/secret/key/database/backup/upload/log/cache paths while allowing `.env.example`; `scripts/protect_secret.ps1` restricts private files to current user + SYSTEM. `README.md` and `chatapp_bot/README.md` now document secure `.env`/ACL setup and no longer publish the legacy weak docs credential. Historical dev log lines exposing an SMTP username/dev OTP print were redacted in `backend_fixed.err.log` and `backend_fixed.out.log`.
- **Windows setup:** copy `python_backend\.env.example` to `python_backend\.env`, replace placeholders with real values, run `powershell -NoProfile -ExecutionPolicy Bypass -File scripts\protect_secret.ps1 -Path python_backend\.env`, and start via `python_backend\run.bat` (or inject variables via Windows service/secret manager; process env wins over `.env`; never use command-line arguments or echo values). Validate without touching `chat.db` via `python_backend\venv\Scripts\python.exe -c "from app.config import validate_runtime_config; validate_runtime_config()"`. Verify ACL with `icacls python_backend\.env`.
- **Test isolation:** `tests/conftest.py` forces an empty temporary `CHATAPP_ENV_FILE` and clears sensitive `CHATAPP_*` variables before app imports so tests never load real `.env`/SMTP secrets or a production database. New `tests/test_secret_configuration.py` adds 10 regression tests (missing/weak/placeholder secret fail closed; partial/invalid/placeholder SMTP validation; parser/override/no-leak errors; valid config + env precedence; SMTP modes; verified-TLS delivery and failure redaction/no code logging; unconfigured fallback; redaction; isolated full auth/email-verification/OTP/password-recovery flow; launcher/example/gitignore hygiene).

### 10.2 Credential rotation runbook (manual, approval required)

1. **Previously exposed SMTP app password/username:** treat as compromised. With operator approval, revoke the old app password in the mail provider account (Gmail: `https://myaccount.google.com/apppasswords`), create a new app password dedicated to ChatApp, update `CHATAPP_SMTP_PASSWORD` in private `.env` or the OS/service secret store without echoing it, reapply/verify ACL, restart the backend, confirm emailed 2FA/password-reset delivery, and verify the old app password is rejected. Do not reuse/commit/print the value; no rotation was performed automatically.
2. **Legacy docs credential:** it was a known weak/default value; docs were already disabled and the value was removed from launcher/`.env`/docs. If docs are needed, set a unique strong ≥16-char `CHATAPP_DOCS_PASSWORD` via private env after approval, behind TLS/access control.
3. **`CHATAPP_SECRET`:** absent at audit time; not generated or rotated. Inject the existing approved production value unchanged if held elsewhere. If none exists, obtain explicit approval before provisioning a new strong random value because rotation invalidates sessions/tokens, resets keyed rate-limit buckets, and may change stable E2EE directory key material. Back up/coordinate before any approved rotation.
4. **Other secrets:** `CHATAPP_E2EE_DIRECTORY_KEY` and `CHATAPP_BACKUP_KEY` require custody/backup and coordinated rotation; `CHATAPP_MODULE_KEY` stays disabled unless explicitly configured; `CHATAPP_SHOW_2FA_CODES` must remain off in production.
5. **Old copies:** purge old launcher/log/backup copies under change control only after credentials are rotated; never expose secrets in tickets, logs, or chat.

### 10.3 Git tracking and history cleanup

- No `.git` repository was found in the workspace root, `python_backend`, `cpp_frontend`, `trusted_web`, or `tunnels`; therefore no tracked files/history existed to clean, and no history was rewritten. Root `.gitignore` was added to prevent future commits of `.env*` (except `.env.example`), `*.pem`/`*.key`/keystores, secrets/credentials directories, `chat.db*`, backups, uploads, logs, and venv/cache paths.
- Before committing later: run `git status --short`, `git ls-files`, `git check-ignore -v python_backend/.env`, and a secret scanner over staged files; confirm `.env` is not staged.
- If an earlier copy exists in Git history containing `run.bat` credentials/logs: rotate credentials first; mirror/backup the repo; purge with `git filter-repo --replace-text replacements.txt` (or BFG `--replace-text`) replacing secret strings with `***REMOVED***`; add the clean files/`.gitignore`; force-push with coordination; expire reflogs/caches, invalidate forks/clones/PR caches, notify collaborators, and verify a fresh clone's history contains no secret. Never assume deleting a file from the latest commit removes it from history.

### 10.4 Validation and remaining risks

- `python -m compileall -q app tests` passed.
- `pytest -q tests`: **64 passed**, 2 Passlib deprecation warnings, **92.31s** (credential-pass rerun; 54 prior + 10 new secret/configuration tests; new file alone 10 passed in 10.05s). Final pass result: **65 passed** in 81.93s (section 11.2).
- `node tests/frontend_e2ee_logic_checks.mjs`: **FRONTEND_E2EE_LOGIC_OK**; `node --check web/app.js web/e2ee.js`: passed.
- New isolated subprocess test confirmed a temp `.env` configuration starts FastAPI on a temp SQLite DB and preserves register/login, email 2FA verification/OTP login, and forgot/reset password flow. Actual `.env` file ACL was verified (owner-only current user + SYSTEM, inheritance disabled). Browser suites were not rerun in the credential pass; they were rerun successfully in the final native-client/distribution pass (section 11).
- **Remaining:** previously exposed SMTP credentials remain potentially compromised until rotated; `CHATAPP_SECRET` is not configured so live startup fails closed until the operator supplies the approved existing value; live `chat.db` remains unversioned/pre-v2 and startup stays fail-closed until approved migration/backup rehearsal; local `.env` ACL does not protect against same-user processes/admins/OS compromise/backups; historical external/recovery copies were not deleted; all prior multi-worker/proxy/E2EE audit/group-DM/legacy-plaintext limitations remain. No live `chat.db` was opened or migrated, no accounts/passwords changed, and no credential rotation/deployment was performed.

## 11. Native Windows client hardening and EXE preparation plan (2026-12-29 final pass)

### 11.1 Implemented controls

- **TLS verification:** removed both `ignoreSslErrors()` bypasses from `cpp_frontend/src/network/ApiClient.cpp` and `WebSocketClient.cpp`; TLS certificate/hostname failures now reject the request/socket and surface an error. WebSocket keeps `QSslSocket::VerifyPeer`.
- **Native WebSocket ticket flow:** added `ApiClient::createWsTicket` (`POST /auth/ws-ticket`); `MainWindow::connectWebSocket` fetches a fresh single-use ticket and `WebSocketClient` sends it only as `Sec-WebSocket-Protocol: chatapp.v1.<ticket>`. Automatic reconnect now emits `reconnectRequested` after bounded backoff so the owner fetches a fresh ticket (the old timer loop never reopened the socket); failed initial handshakes and origin failover also obtain fresh tickets. Logout/origin switch invalidates in-flight callbacks. JWTs are no longer placed in WebSocket URLs.
- **Remembered-device token protection:** `cpp_frontend/src/utils/Settings.cpp` (new) encrypts `trusted_token_dpapi/<username>` with Windows DPAPI current-user scope + application entropy. Legacy plaintext `trusted_token/<username>` QSettings entries are migrated and removed on read; encryption failure never falls back to plaintext. `CMakeLists.txt` compiles `Settings.cpp` and links `Crypt32`.
- **Device-token transport/logging:** `ApiClient::getDevices` sends `X-ChatApp-Device-Token` as a header rather than `?current_token=`; backend `GET /auth/devices` accepts the header with precedence and retains a length-bounded legacy query fallback for old clients. `log_redaction.py` now masks `current_token`, `device_token`, `trusted_token`, and `temp_token` in query/JSON patterns.
- **Removed displayed dev credentials:** `WebShellWindow::toggleDeveloperMode` no longer embeds/displays `dev_testing`/default-password/fixed 2FA code values; developer mode shows only server origin/instructions.
- **Native RichText hardening:** `MessageWidget` escapes reply author/content and embed title/description; `MarkdownRenderer` allows only explicit `http(s)://` Markdown links (other schemes remain inert text) and linkifies bare URLs without touching generated anchors.
- **Smoke test and docs:** `python_backend/test_backend.py` now uses ticket subprotocol connection and checks legacy plaintext DM rejection; `README.md`, `SECURITY_REMEDIATION_REPORT.md`, and the new `WINDOWS_DISTRIBUTION_PLAN.md` were updated. No production EXE/installer was built, signed, or distributed.

### 11.2 Final verification (exact)

- `python -m compileall -q app tests`: passed.
- `pytest -q tests`: **65 passed**, 2 Passlib deprecation warnings, **81.93s** (54 prior + 10 secret/config + 1 native/device-header regression). All tests used isolated temp DB/env/uploads/backups.
- `node tests/frontend_e2ee_logic_checks.mjs`: **FRONTEND_E2EE_LOGIC_OK**; `node --check web/app.js web/e2ee.js`: passed.
- Isolated temporary server/DB + 7 fresh headless Chrome profiles: `BROWSER_E2EE_E2E_OK`, `SIMULTANEOUS_E2EE_OK`, `BROWSER_SECURITY_UI_OK`; server log scan after suites: `chatapp.v1.` hits **0**, query-token hits **0**; temp server/DB/profiles removed afterward.
- `test_backend.py` against isolated temp server/DB: **28 passed, 0 failed** (ticket issuance/connection, channel messaging, reactions, edits/deletes, typing, plaintext-DM rejection, REST/friends/auth guard).
- `cpp_frontend/build_classic.bat`: **succeeded**; `cpp_frontend/build.bat`: **succeeded** (Qt 6.8.3/MSVC). These are local development builds, not signed release artifacts.
- Live `chat.db` read-only inspection: size 4,968,448 bytes, LastWriteTime 2026-12-27 20:42:41, SHA-256 `FE15AC7CAC24F867A25B4B88CA6BF4E0F1C6932D1C5BDAB09FB51EB3776BAEB3`, `PRAGMA quick_check=ok`, `user_version=0`, 51 tables, no `schema_migrations`, no `auth_rate_limits`; no tests opened or modified it. `.env` remains owner-only (current user + SYSTEM, inheritance disabled).

### 11.3 Remaining work/approval for native client and packaging

- Runtime C++ GUI/network E2E, a C++ TLS-negative test, and live Windows DPAPI legacy-token migration are not automated/executed; they are covered by static assertions plus successful compilation at this time. The classic native UI lacks E2EE DMs and should be labeled compatibility-only or omitted from release; the full Web Shell/web client is the supported E2EE client.
- `WINDOWS_DISTRIBUTION_PLAN.md` is a plan only. Before packaging: add environment-driven host/port/data-upload paths (current defaults are source-relative/development-oriented), provide/validate a Windows service wrapper with redacted rotating file logs and graceful shutdown, run clean-VM install/upgrade/rollback/backup-restore/firewall tests, code-sign all binaries/installer, and resolve all prior production gates (owner rotation/provisioning, approved live migration/backup rehearsal, independent E2EE/WASM audit, reverse-proxy/topology decision, single-vs-multi-worker decision).
- Previously installed native clients with old URL-token/unverified-TLS/plaintext-QSettings behavior must be upgraded; the legacy `/auth/devices?current_token=` fallback remains for backward compatibility and still requires reverse-proxy log redaction.
