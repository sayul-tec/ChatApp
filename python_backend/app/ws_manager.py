"""WebSocket connection manager: tracks live connections and broadcasts."""
import asyncio
import json
from datetime import datetime, timezone
from typing import Any

from fastapi import WebSocket


def now_iso() -> str:
    now = datetime.now(timezone.utc)
    return now.strftime("%Y-%m-%dT%H:%M:%S.") + f"{now.microsecond // 1000:03d}Z"


def ws_payload(message_type: int, payload: dict, request_id: str = "") -> str:
    """Build a protocol message string the C++ client understands."""
    return json.dumps({
        "type": message_type,
        "request_id": request_id,
        "timestamp": now_iso(),
        "payload": payload,
    })


class ConnectionManager:
    def __init__(self):
        # user_id -> set of websockets
        self._connections: dict[str, set[WebSocket]] = {}
        # websocket -> send lock, so concurrent broadcasts/signals to the same
        # socket are serialized instead of racing inside the ASGI send().
        self._send_locks: dict[WebSocket, asyncio.Lock] = {}
        # websocket -> login session id (for per-session logout/revocation)
        self._sessions: dict[WebSocket, str] = {}
        self._lock = asyncio.Lock()

    async def connect(self, websocket: WebSocket, user_id: str,
                      session_id: str = "", subprotocol: str | None = None):
        await websocket.accept(subprotocol=subprotocol)
        async with self._lock:
            self._connections.setdefault(user_id, set()).add(websocket)
            self._send_locks[websocket] = asyncio.Lock()
            if session_id:
                self._sessions[websocket] = session_id

    async def disconnect(self, websocket: WebSocket, user_id: str,
                         session_id: str = ""):
        async with self._lock:
            conns = self._connections.get(user_id)
            if conns:
                conns.discard(websocket)
                if not conns:
                    self._connections.pop(user_id, None)
            self._send_locks.pop(websocket, None)
            self._sessions.pop(websocket, None)

    def is_online(self, user_id: str) -> bool:
        return bool(self._connections.get(user_id))

    def online_user_ids(self) -> list[str]:
        return list(self._connections.keys())

    def connection_count(self) -> int:
        """Total open sockets (a user may have more than one device/tab)."""
        return sum(len(conns) for conns in self._connections.values())

    async def send_to_user(self, user_id: str, message: str):
        conns = list(self._connections.get(user_id, ()))
        for ws in conns:
            lock = self._send_locks.get(ws)
            if lock is None:
                continue
            try:
                async with lock:
                    await ws.send_text(message)
            except Exception:
                pass

    async def send_to_users(self, user_ids: list[str], message: str, exclude: str = ""):
        tasks = [
            self.send_to_user(uid, message)
            for uid in set(user_ids)
            if uid and uid != exclude
        ]
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    async def broadcast(self, message: str, exclude: str = ""):
        all_ids = [uid for uid in self.online_user_ids() if uid != exclude]
        await self.send_to_users(all_ids, message)

    async def close_user(self, user_id: str, code: int = 4000, reason: str = ""):
        """Force-close every socket a user has open (deactivate/delete/kick)."""
        for ws in list(self._connections.get(user_id, ())):
            self._send_locks.pop(ws, None)
            self._sessions.pop(ws, None)
            try:
                await ws.close(code=code, reason=reason)
            except Exception:
                pass
        self._connections.pop(user_id, None)

    async def close_session(self, user_id: str, session_id: str,
                            code: int = 4000, reason: str = ""):
        """Close only sockets authenticated by one revoked login session."""
        if not session_id:
            return
        targets = [
            ws for ws in list(self._connections.get(user_id, ()))
            if self._sessions.get(ws) == session_id
        ]
        for ws in targets:
            self._send_locks.pop(ws, None)
            self._sessions.pop(ws, None)
            try:
                await ws.close(code=code, reason=reason)
            except Exception:
                pass


manager = ConnectionManager()
