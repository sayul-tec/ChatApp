# ChatApp - Real-time Chat Application
# C++ Qt Frontend + Python FastAPI Backend  (ACTUAL structure - builds green)

## Status: COMPLETE — client builds with zero errors, backend passes 28/28 e2e tests.

## Project Structure
ChatApp/
├── README.md               # How to run (start here)
├── start_all.bat           # Starts backend + client together
├── cpp_frontend/           # C++ Qt Application  (ChatAppClient.exe)
│   ├── CMakeLists.txt
│   ├── build.bat           # vcvarsall -> cmake (Ninja) -> windeployqt
│   ├── src/
│   │   ├── main.cpp
│   │   ├── network/
│   │   │   ├── WebSocketClient.h/cpp    # reconnect, heartbeat, req/resp
│   │   │   ├── ApiClient.h/cpp          # REST client (Qt Network)
│   │   │   └── MessageProtocol.h        # header-only wire format
│   │   ├── models/         # header-only, JSON serialization
│   │   │   ├── User.h
│   │   │   ├── Server.h
│   │   │   ├── Channel.h
│   │   │   ├── Message.h   # + Reaction, Attachment, Embed
│   │   │   └── DM.h
│   │   ├── ui/
│   │   │   ├── MainWindow.h/cpp
│   │   │   ├── LoginWidget.h/cpp
│   │   │   ├── RegisterWidget.h/cpp
│   │   │   ├── ServerListWidget.h/cpp
│   │   │   ├── ChannelListWidget.h/cpp
│   │   │   ├── ChatViewWidget.h/cpp
│   │   │   └── MessageWidget.h/cpp
│   │   └── utils/
│   │       ├── Settings.h               # header-only QSettings singleton
│   │       ├── EmojiPicker.h/cpp        # categories + frequent uses
│   │       └── MarkdownRenderer.h/cpp
│   ├── resources/
│   │   ├── resources.qrc
│   │   └── styles.qss
│   └── build/              # CMake build output + deployed Qt DLLs
│       └── ChatAppClient.exe
├── python_backend/         # Python FastAPI Server
│   ├── requirements.txt
│   ├── run.bat             # venv + pip install + uvicorn
│   ├── test_backend.py     # 28 end-to-end checks
│   ├── chat.db             # SQLite (created at first start)
│   ├── uploads/            # uploaded files served at /uploads
│   └── app/
│       ├── __init__.py
│       ├── main.py         # FastAPI app, /ws endpoint, lifespan
│       ├── config.py       # ports, secrets, paths
│       ├── database.py     # engine, SessionLocal, init_db
│       ├── models.py       # SQLAlchemy models (11 tables)
│       ├── security.py     # PBKDF2 hashing + JWT (python-jose)
│       ├── deps.py         # get_current_user, token->user
│       ├── serializers.py  # model -> client JSON (Qt-compatible)
│       ├── ws_manager.py   # ConnectionManager (broadcasts)
│       ├── ws_handlers.py  # protocol dispatcher (types 100-999)
│       └── routers/
│           ├── __init__.py
│           ├── auth.py     # register/login/refresh/logout
│           ├── users.py    # me, profile, search, friends, blocks, avatar
│           ├── servers.py  # CRUD, join/leave, members, invites, channels
│           ├── channels.py # messages, pins, search, reactions, files
│           └── dms.py      # list/create DMs, DM messages

## Wire format (shared contract - see MessageProtocol.h)
Every frame: { "type": int, "request_id": "uuid", "timestamp": ISO-8601,
               "payload": {...} }
- Request -> response: server echoes request_id (client matches callback)
- Broadcasts: empty request_id (client routes to event handlers)
- Client sends BINARY frames (JSON bytes); server sends TEXT frames (JSON)

## Key protocol types
100s connect/heartbeat | 200s auth | 300s servers | 400s channels
500s messages (500 new, 501 update, 502 delete, 505/506 reactions, 509 search)
600s DMs | 700s users | 800s reactions | 999 error

## Build notes
- Qt 6.8.3 msvc2022_64 at C:\Qt\6.8.3\msvc2022_64  (qtwebsockets module REQUIRED)
- VS 2026 BuildTools; build.bat uses bundled CMake+Ninja from:
  C:\Program Files (x86)\Microsoft Visual Studio\18\BuildTools\Common7\IDE\CommonExtensions\Microsoft\CMake
- Client expects backend at http://localhost:8000/api/v1 and ws://localhost:8000/ws
