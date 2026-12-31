"""ChatApp backend - FastAPI + WebSocket server."""
import asyncio
import base64
import binascii
import os
import re
import secrets
from contextlib import asynccontextmanager
from datetime import datetime, timezone

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles

from .config import (
    UPLOAD_DIR,
    BASE_DIR,
    DOCS_USERNAME,
    DOCS_PASSWORD,
    validate_runtime_config,
)
from .database import init_db, SessionLocal
from .defaults import ensure_public_server
from .deps import validate_session_token
from .module_loader import load_modules
from .log_redaction import install_log_redaction
from . import community as community_programs
from . import cutscenes as cutscene_lib
from . import stories as story_lib
from . import presence
from . import voice_rooms
from .routers import auth, users, servers, channels, dms, uploads, admin, community, credits, events, dev, bots, push, saved, e2ee as e2ee_routes
from .routers import cutscenes as cutscene_routes
from .routers import stories as story_routes
from .routers import shop as shop_routes
from .routers import server_folders as server_folders_routes
from .routers.uploads import IMAGE_SUFFIXES, MEDIA_TYPES, is_valid_stored_image
from .security import hash_ws_ticket
from .ws_manager import manager
from .ws_handlers import handle_ws_message, notify_presence


@asynccontextmanager
async def lifespan(app: FastAPI):
    validate_runtime_config()
    install_log_redaction()
    init_db()
    # Make sure the shared room exists and everyone is in it
    db = SessionLocal()
    try:
        ensure_public_server(db)
        community_programs.sync_all_automatic(db)
        cutscene_lib.ensure_builtin_templates(db)
    except Exception:
        pass
    finally:
        db.close()
    # Drop-in modules: every trusted .py in python_backend/modules/
    load_modules(app)
    yield


app = FastAPI(title="ChatApp API", version="1.0.0", lifespan=lifespan)

# Same-origin by default. Only explicitly configured origins (comma-separated
# CHATAPP_CORS_ORIGINS) receive CORS access; wildcard origins are refused.
_cors_origins = [
    origin.strip().rstrip("/")
    for origin in os.environ.get("CHATAPP_CORS_ORIGINS", "").split(",")
    if origin.strip()
]
if _cors_origins:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=_cors_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type"],
    )


_WEB_CSP = (
    "default-src 'self'; "
    "script-src 'self' blob: 'wasm-unsafe-eval'; "
    "style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data: blob:; "
    "media-src 'self' blob:; "
    "connect-src 'self' ws: wss:; "
    "worker-src 'self' blob:; "
    "object-src 'none'; base-uri 'self'; frame-ancestors 'none'; form-action 'self'"
)


@app.middleware("http")
async def security_headers(request, call_next):
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(self), geolocation=()")
    path = request.url.path
    if (path in {"/", "/landing", "/privacy", "/terms", "/reset"}
            or path.startswith("/web")):
        response.headers.setdefault("Content-Security-Policy", _WEB_CSP)
    elif path.startswith("/api/"):
        response.headers.setdefault("Content-Security-Policy", "default-src 'none'; frame-ancestors 'none'")
    return response


@app.middleware("http")
async def protect_developer_docs(request, call_next):
    """Password-protect the API explorer and its OpenAPI document."""
    path = request.url.path
    protected = (
        path in {"/docs", "/redoc", "/openapi.json", "/api/v1/openapi.json"}
        or path.startswith("/docs/")
        or path.startswith("/redoc/")
    )
    if not protected:
        return await call_next(request)

    if not DOCS_USERNAME or not DOCS_PASSWORD:
        return Response(status_code=404)

    authorization = request.headers.get("authorization", "")
    if authorization.startswith("Basic "):
        try:
            decoded = base64.b64decode(authorization[6:], validate=True).decode("utf-8")
            username, separator, password = decoded.partition(":")
            if separator and secrets.compare_digest(username.encode("utf-8"), DOCS_USERNAME.encode("utf-8")) \
                    and secrets.compare_digest(password.encode("utf-8"), DOCS_PASSWORD.encode("utf-8")):
                return await call_next(request)
        except (binascii.Error, ValueError, UnicodeDecodeError):
            pass

    return Response(
        status_code=401,
        content="Authentication required",
        media_type="text/plain",
        headers={"WWW-Authenticate": 'Basic realm="ChatApp Docs", charset="UTF-8"'},
    )


@app.middleware("http")
async def no_cache_web_assets(request, call_next):
    """Make browsers re-check the web shell so mobile/PWA updates apply."""
    response = await call_next(request)
    public_pages = {"/", "/privacy", "/terms", "/landing"}
    if (request.url.path in public_pages or request.url.path == "/reset"
            or request.url.path == "/web" or request.url.path.startswith("/web/")):
        response.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
        response.headers["Pragma"] = "no-cache"
        response.headers["Expires"] = "0"
    return response

# REST API
API_PREFIX = "/api/v1"
app.include_router(auth.router, prefix=API_PREFIX)
app.include_router(users.router, prefix=API_PREFIX)
app.include_router(servers.router, prefix=API_PREFIX)
app.include_router(bots.router, prefix=API_PREFIX)
app.include_router(channels.router, prefix=API_PREFIX)
app.include_router(dms.router, prefix=API_PREFIX)
app.include_router(e2ee_routes.router, prefix=API_PREFIX)
app.include_router(uploads.router, prefix=API_PREFIX)
app.include_router(admin.router, prefix=API_PREFIX)
app.include_router(credits.router, prefix=API_PREFIX)
app.include_router(community.router, prefix=API_PREFIX)
app.include_router(events.router, prefix=API_PREFIX)
app.include_router(dev.router, prefix=API_PREFIX)
app.include_router(push.router, prefix=API_PREFIX)
app.include_router(saved.router, prefix=API_PREFIX)
app.include_router(cutscene_routes.router, prefix=API_PREFIX)
app.include_router(story_routes.router, prefix=API_PREFIX)
app.include_router(shop_routes.router, prefix=API_PREFIX)
app.include_router(server_folders_routes.router, prefix=API_PREFIX)

# Uploads are served by a hardened handler instead of StaticFiles: only
# verified images and passive audio/video are inline, everything else is a
# forced attachment in an opaque sandboxed context.
_SAFE_UPLOAD_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,180}$")


@app.get("/uploads/{filename:path}", include_in_schema=False)
def serve_upload(filename: str):
    if (not _SAFE_UPLOAD_NAME.match(filename) or "/" in filename or "\\" in filename
            or ".." in filename):
        return Response(status_code=404)
    upload_root = UPLOAD_DIR.resolve()
    path = (upload_root / filename).resolve()
    if path.parent != upload_root or not path.is_file():
        return Response(status_code=404)

    suffix = path.suffix.lower()
    inline = False
    media_type = "application/octet-stream"
    if suffix in IMAGE_SUFFIXES and is_valid_stored_image(path):
        media_type = IMAGE_SUFFIXES[suffix]
        inline = True
    elif suffix in MEDIA_TYPES:
        media_type = MEDIA_TYPES[suffix]
        inline = True
    disposition = "inline" if inline else "attachment"
    headers = {
        "Content-Disposition": f'{disposition}; filename="{path.name}"',
        "Content-Security-Policy": "default-src 'none'; sandbox",
        "X-Content-Type-Options": "nosniff",
        "Cross-Origin-Resource-Policy": "same-origin",
        "Cache-Control": "private, max-age=3600",
    }
    return FileResponse(path, media_type=media_type, headers=headers)


# Web client (the HTML version) - served at /web/
WEB_DIR = BASE_DIR / "web"
app.mount("/web", StaticFiles(directory=str(WEB_DIR), html=True), name="web")


@app.get("/reset", include_in_schema=False)
def reset_page():
    """Cache-reset escape hatch outside the /web service-worker scope."""
    return FileResponse(WEB_DIR / "reset.html", media_type="text/html")


@app.get("/api/v1/health")
def health():
    return {"status": "ok", "service": "ChatApp", "version": "1.0.0"}


@app.get("/health")
def health_alias():
    return {"status": "ok", "service": "ChatApp", "version": "1.0.0"}


@app.get("/", include_in_schema=False)
def landing_page():
    """Public landing page. The chat client itself lives at /web/."""
    return FileResponse(WEB_DIR / "landing.html", media_type="text/html")


@app.get("/landing", include_in_schema=False)
def landing_alias():
    return FileResponse(WEB_DIR / "landing.html", media_type="text/html")


@app.get("/privacy", include_in_schema=False)
def privacy_page():
    return FileResponse(WEB_DIR / "privacy.html", media_type="text/html")


@app.get("/terms", include_in_schema=False)
def terms_page():
    return FileResponse(WEB_DIR / "terms.html", media_type="text/html")


WS_TICKET_SUBPROTOCOL_PREFIX = "chatapp.v1."


def _ws_ticket_from_subprotocol(websocket: WebSocket) -> tuple[str, str]:
    """Return (accepted subprotocol, opaque ticket) from Sec-WebSocket-Protocol.

    Tickets are never read from the URL/query string, so reverse-proxy access
    logs cannot capture them in a request line.  The browser offers one
    ``chatapp.v1.<ticket>`` protocol and the server echoes it on acceptance.
    """
    raw = websocket.headers.get("sec-websocket-protocol", "")
    matches: list[tuple[str, str]] = []
    for part in raw.split(","):
        protocol = part.strip()
        if not protocol.startswith(WS_TICKET_SUBPROTOCOL_PREFIX):
            continue
        ticket = protocol[len(WS_TICKET_SUBPROTOCOL_PREFIX):]
        if ticket and len(ticket) <= 256:
            matches.append((protocol, ticket))
    if len(matches) != 1:
        return "", ""
    return matches[0]


@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket):
    # Authenticate via a short-lived single-use ticket in a subprotocol header,
    # never a JWT or ticket in the URL.
    accepted_protocol, ticket = _ws_ticket_from_subprotocol(websocket)
    if not accepted_protocol or not ticket:
        await websocket.close(code=4401, reason="Unauthorized")
        return
    db = SessionLocal()
    try:
        from . import models
        now = models.utcnow()
        ticket_hash = hash_ws_ticket(ticket)
        row = db.query(models.WebSocketTicket).filter(
            models.WebSocketTicket.ticket_hash == ticket_hash,
        ).first()
        if row is None or row.used_at is not None:
            await websocket.close(code=4401, reason="Unauthorized")
            return
        expires = row.expires_at
        if expires is not None:
            exp_utc = expires.replace(tzinfo=timezone.utc) if expires.tzinfo is None else expires
            if exp_utc <= datetime.now(timezone.utc):
                await websocket.close(code=4401, reason="Ticket expired")
                return
        consumed = db.query(models.WebSocketTicket).filter(
            models.WebSocketTicket.id == row.id,
            models.WebSocketTicket.used_at.is_(None),
        ).update({"used_at": now}, synchronize_session=False)
        if consumed != 1:
            db.rollback()
            await websocket.close(code=4401, reason="Unauthorized")
            return
        session = db.query(models.AuthSession).filter(
            models.AuthSession.id == row.session_id,
            models.AuthSession.user_id == row.user_id,
        ).first()
        if session is None:
            db.rollback()
            await websocket.close(code=4401, reason="Unauthorized")
            return
        user = validate_session_token(
            db, row.user_id, row.session_id, int(session.token_version or 0)
        )
        db.commit()
        if user is None:
            await websocket.close(code=4401, reason="Unauthorized")
            return
        user_id = user.id
        session_id = row.session_id
        token_version = int(session.token_version or 0)
        # Snapshot values needed outside the DB session.
        user_obj = user
        db.expunge(user_obj)
    finally:
        db.close()

    await manager.connect(websocket, user_id, session_id, subprotocol=accepted_protocol)
    presence.on_connect(user_id)
    await notify_presence(user_obj, online=True)

    def session_still_valid() -> bool:
        check_db = SessionLocal()
        try:
            return validate_session_token(
                check_db, user_id, session_id, token_version
            ) is not None
        finally:
            check_db.close()

    try:
        while True:
            try:
                message = await asyncio.wait_for(websocket.receive(), timeout=15.0)
            except asyncio.TimeoutError:
                if not session_still_valid():
                    await websocket.close(code=4401, reason="Session expired")
                    break
                continue
            if message.get("type") == "websocket.disconnect":
                break
            if not session_still_valid():
                await websocket.close(code=4401, reason="Session expired")
                break
            raw = message.get("bytes")
            if raw is not None:
                try:
                    text = raw.decode("utf-8")
                except UnicodeDecodeError:
                    continue
            else:
                text = message.get("text") or ""
            if text:
                await handle_ws_message(user_obj, text)
    except WebSocketDisconnect:
        pass
    except Exception:
        pass
    finally:
        await manager.disconnect(websocket, user_id, session_id)
        if not manager.is_online(user_id):
            try:
                await voice_rooms.leave_all(user_id, reason="disconnected")
            except Exception:
                pass
        # Keep the user online for a short grace period: reloads, network
        # blips and app restarts should not flash them offline for everyone.
        presence.on_disconnect(user_id, lambda: notify_presence(user_obj, online=False))


if __name__ == "__main__":
    from .launcher import main as _launcher_main

    raise SystemExit(_launcher_main())
