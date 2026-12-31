
# ChatApp — Real-Time Chat (C++ / Qt + Python / FastAPI)

A full-featured Discord-style chat application:

- **Frontend:** C++20, Qt 6 Widgets (`cpp_frontend/`)
- **Backend:** Python 3.11, FastAPI + WebSockets (`python_backend/`)
- **Database:** SQLite
- **Theme:** dark UI with cyan (`#00ffff`) accents

## Features

| Feature | Status |
|---|---|
| User accounts (register / login / JWT refresh) | ✅ |
| Servers (create, join by invite code, leave) | ✅ |
| Channels (text channels, categories, creation) | ✅ |
| Real-time messaging over WebSocket | ✅ |
| Replies (quoted preview) | ✅ |
| Message edits (`(edited)` marker) | ✅ |
| Message deletion (with confirm) | ✅ |
| Emoji reactions (add/remove, grouped counts) | ✅ |
| Typing indicators | ✅ |
| Presence (online/offline broadcasts) | ✅ |
| Direct messages (1:1, deduplicated) | ✅ |
| User search | ✅ |
| Friend requests (send/accept/reject/remove) | ✅ |
| Block / unblock users | ✅ |
| Markdown rendering (bold, italic, code, links, mentions) | ✅ |
| Emoji picker with categories + frequent uses | ✅ |
| Message search (REST + WS) | ✅ |
| Pinned messages | ✅ |
| File upload endpoint (25 MB max) | ✅ |
| Settings persistence (theme, fonts, keybinds, window state) | ✅ |

## Running

### 1. Start the backend

```bat
cd C:\Users\User\ChatApp\python_backend
run.bat
```

That creates a virtualenv, installs `requirements.txt`, secures the private `.env`
permissions, validates required configuration, and serves:

- REST API: `http://localhost:8000/api/v1`
- WebSocket: `ws://localhost:8000/ws` using a short-lived single-use ticket from `POST /api/v1/auth/ws-ticket`, sent as `Sec-WebSocket-Protocol: chatapp.v1.<ticket>` (tickets and JWTs in the URL are rejected)
- Interactive docs: disabled (404) unless a strong non-default `CHATAPP_DOCS_PASSWORD` is supplied; otherwise served at `http://localhost:8000/docs`

#### Configure secrets securely (Windows)

Never put SMTP, API, docs, or application secrets in `run.bat`, command-line
arguments, source files, logs, or Git. Put local secrets in
`python_backend\.env` (loaded automatically by `app\config.py`); OS/service
environment variables of the same name take precedence.

1. Copy `python_backend\.env.example` to `python_backend\.env` and replace every
   `CHANGE_ME` placeholder. Use the existing/approved `CHATAPP_SECRET` for an
   existing deployment; do not rotate it without approval. For a new deployment
   generate it locally with `python -c "import secrets; print(secrets.token_urlsafe(48))"`
   and never echo real values into logs or scripts.
2. Restrict the file to your Windows account and SYSTEM:

   ```powershell
   powershell -NoProfile -ExecutionPolicy Bypass -File scripts\protect_secret.ps1 -Path python_backend\.env
   ```

   `run.bat` reapplies this per-user ACL before starting and refuses to start if
   it fails. `icacls python_backend\.env` should show only your account and
   `SYSTEM` (inheritance disabled).
3. Do not commit `.env`, keys, logs, databases, uploads, or backups; the root
   `.gitignore` excludes them. Rotate any credential that was ever stored in
   plaintext or committed, following `SECURITY_REMEDIATION_REPORT.md` and
   `PRODUCTION_READINESS_PLAN.md`. `CHATAPP_SHOW_2FA_CODES` is test-only and must
   remain unset/0 in production. `CHATAPP_SMTP_SECURITY` defaults to `starttls`
   for port 587 (and non-465 ports) and `ssl` for port 465; certificate and
   hostname verification are always enforced.

### 2. Start the client

```bat
C:\Users\User\ChatApp\cpp_frontend\build\ChatAppClient.exe
```

Register an account, sign in, then click the **+** button in the server rail to create your first server (a `#general` channel is created automatically).

## Building the client from source

```bat
cd C:\Users\User\ChatApp\cpp_frontend
build.bat
```

Requirements: Qt 6.8.3 `msvc2022_64` (with the **qtwebsockets** module), VS 2022/2026 Build Tools. `build.bat` uses the bundled CMake + Ninja from the VS Build Tools and runs `windeployqt` automatically.

### Server failover

`server.txt` next to the client may contain one server URL per line, in
preference order. The client uses the next line when a request fails to connect
or the tunnel returns a 5xx (for example, a tunnel that is up while its backend
is down). The web shell tries the next URL before showing its offline page, and
the classic API/WebSocket move to the server that answered.

The packaged `ChatAppClient.zip` is the small classic-only build. To build it
locally without Qt WebEngine:

```bat
cd C:\Users\User\ChatApp\cpp_frontend
build_classic.bat
```

The full build (default, `build.bat`) includes the web shell and is the
supported client for E2EE direct messages. The classic-only native UI does not
implement E2EE DMs and should be treated as compatibility-only; both clients
now verify TLS certificates/hostnames, fetch a single-use WebSocket ticket
(`chatapp.v1.<ticket>` subprotocol, never a URL token), and the classic client
protects its remembered-device token with Windows DPAPI.

**Distribution warning:** the local `build/` and `build_classic/` outputs and
`ChatAppClient.zip` are development artifacts, not signed production releases.
Do not distribute an EXE/installer until the gates in
[`WINDOWS_DISTRIBUTION_PLAN.md`](WINDOWS_DISTRIBUTION_PLAN.md) are satisfied.

## Testing

Run the isolated automated tests from `python_backend` (they use temporary
databases, environment files, uploads, and backups; they never open the live
`chat.db` or production `.env`):

```bat
cd C:\Users\User\ChatApp\python_backend
venv\Scripts\python.exe -m pytest -q tests
venv\Scripts\python.exe -m compileall -q app tests
node tests\frontend_e2ee_logic_checks.mjs
node --check web\app.js web\e2ee.js
```

The real-browser suites (`tests\browser_e2ee_e2e.py`,
`tests\browser_e2ee_simultaneous.py`, `tests\browser_security_ui.py`) require
an isolated temporary server/database on `127.0.0.1:8105` and fresh headless
Chrome profiles on the configured debugging ports; never point them at the live
database. `test_backend.py` is an optional HTTP/WebSocket smoke test that must
also be run only against an isolated temporary server (for example
`CHATAPP_TEST_BASE=http://127.0.0.1:<port>/api/v1`), never a live deployment.

## Architecture

```
cpp_frontend/
  src/network/    WebSocketClient (reconnect, heartbeat, request-response)
                  ApiClient (REST), MessageProtocol.h (shared wire format)
  src/models/     User, Server, Channel, Message, DM (JSON serialization)
  src/ui/         LoginWidget, RegisterWidget, MainWindow, ServerListWidget,
                  ChannelListWidget, ChatViewWidget, MessageWidget
  src/utils/      Settings (QSettings singleton), EmojiPicker, MarkdownRenderer

python_backend/
  app/main.py         FastAPI app, /ws endpoint, lifespan DB init
  app/ws_handlers.py  Dispatcher for protocol message types (100–999)
  app/ws_manager.py   ConnectionManager (per-user sockets, broadcasts)
  app/models.py       SQLAlchemy models (users, servers, channels, messages,
                      reactions, attachments, DMs, friendships, blocks)
  app/routers/        auth, users, servers, channels, dms (REST)
  app/security.py     PBKDF2 password hashing + JWT
```

### Wire protocol

Both directions use JSON documents (sent as WebSocket binary frames by the Qt client):

```json
{ "type": 407, "request_id": "uuid", "timestamp": "2026-10-15T12:00:00.000Z",
  "payload": { "channel_id": "...", "content": "hi" } }
```

- Requests carry a `request_id`; the server echoes it in the response so the client can match the callback.
- Broadcast events (new messages, edits, reactions, typing, presence) use an **empty** `request_id` so they route to event handlers.
- Full message-type table: `cpp_frontend/src/network/MessageProtocol.h`.

# ChatApp
54f3a3381efe69e092dcf5f2a1cc2b664ddfb0f1
