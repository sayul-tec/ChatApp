"""Drop-in server voice rooms ("group calls") over the existing WebSocket.

Voice calls are live, ephemeral sessions, so room membership is kept in memory.
Clients use a WebRTC mesh for media and this module only handles presence and
signed-in relay of SDP/ICE messages between members of the same voice channel.
"""
from __future__ import annotations

from .database import SessionLocal
from . import models
from .ws_manager import manager, now_iso, ws_payload

# Voice channel protocol (types 840-847; 800-806 stay reserved for 1:1 calls).
VOICE_JOIN = 840
VOICE_LEAVE = 841
VOICE_ROOM = 842
VOICE_PARTICIPANT_JOIN = 843
VOICE_PARTICIPANT_LEAVE = 844
VOICE_STATE = 845
VOICE_SIGNAL = 846
VOICE_ROOM_UPDATE = 847


async def _error(user: models.User, request_id: str, code: str, message: str):
    await manager.send_to_user(
        user.id,
        ws_payload(999, {"code": code, "message": message}, request_id),
    )


def _participant(user: models.User, flags: dict | None = None) -> dict:
    flags = flags or {}
    return {
        "user_id": user.id,
        "username": user.username,
        "avatar_url": getattr(user, "avatar_url", "") or "",
        "mic": bool(flags.get("mic", True)),
        "cam": bool(flags.get("cam", False)),
        "screen": bool(flags.get("screen", False)),
        "joined_at": now_iso(),
    }


class VoiceRoomHub:
    """In-memory map of voice channel id -> live participants."""

    def __init__(self):
        # channel_id -> {"server_id": str, "participants": {user_id: dict}}
        self.rooms: dict[str, dict] = {}
        # user_id -> channel_id (a user is in at most one voice room)
        self.user_room: dict[str, str] = {}

    def snapshot_for_channel(self, channel_id: str) -> list[dict]:
        room = self.rooms.get(channel_id)
        if not room:
            return []
        return [dict(p) for p in room["participants"].values()]

    def snapshot_for_server(self, server_id: str) -> dict[str, list[dict]]:
        out: dict[str, list[dict]] = {}
        for channel_id, room in self.rooms.items():
            if room.get("server_id") != server_id:
                continue
            participants = [dict(p) for p in room["participants"].values()]
            if participants:
                out[channel_id] = participants
        return out

    def is_in_room(self, user_id: str, channel_id: str) -> bool:
        return self.user_room.get(user_id) == channel_id

    def _remove_locked(self, user_id: str):
        channel_id = self.user_room.pop(user_id, None)
        if not channel_id:
            return None
        room = self.rooms.get(channel_id)
        if not room:
            return None
        participant = room["participants"].pop(user_id, None)
        server_id = room["server_id"]
        if not room["participants"]:
            self.rooms.pop(channel_id, None)
        if not participant:
            return None
        return channel_id, server_id, participant


voice_hub = VoiceRoomHub()


async def _broadcast_room_update(server_id: str, channel_id: str):
    """Tell online server members the current participant list for a room."""
    if not server_id:
        return
    db = SessionLocal()
    try:
        member_ids = [
            r[0]
            for r in db.query(models.ServerMember.user_id)
            .filter(models.ServerMember.server_id == server_id)
            .all()
        ]
    finally:
        db.close()
    if not member_ids:
        return
    await manager.send_to_users(
        member_ids,
        ws_payload(
            VOICE_ROOM_UPDATE,
            {
                "channel_id": channel_id,
                "server_id": server_id,
                "participants": voice_hub.snapshot_for_channel(channel_id),
            },
        ),
    )


async def _announce_leave(channel_id: str, server_id: str, user_id: str, reason: str):
    room = voice_hub.rooms.get(channel_id)
    if room:
        remaining = [uid for uid in room["participants"].keys() if uid != user_id]
        if remaining:
            await manager.send_to_users(
                remaining,
                ws_payload(
                    VOICE_PARTICIPANT_LEAVE,
                    {"channel_id": channel_id, "user_id": user_id, "reason": reason},
                ),
            )
    await _broadcast_room_update(server_id, channel_id)


async def _join_voice(user: models.User, payload: dict, request_id: str, db):
    channel_id = str(payload.get("channel_id") or "")
    channel = db.query(models.Channel).filter(models.Channel.id == channel_id).first()
    if not channel or channel.type != 1:
        await _error(user, request_id, "INVALID", "Voice channel not found")
        return
    member = db.query(models.ServerMember).filter(
        models.ServerMember.server_id == channel.server_id,
        models.ServerMember.user_id == user.id,
    ).first()
    if not member:
        await _error(user, request_id, "FORBIDDEN", "You are not a member of this server")
        return

    flags = {
        "mic": payload.get("mic", True),
        "cam": payload.get("cam", False),
        "screen": payload.get("screen", False),
    }

    # A join always starts a fresh room session for this user. If they were
    # already in a room (moving channels, reloading, or reconnecting), peers
    # are told to drop the old connection before the new offer arrives.
    old = voice_hub._remove_locked(user.id)
    if old:
        old_channel, old_server, _old_participant = old
        await _announce_leave(old_channel, old_server, user.id, "moved")

    room = voice_hub.rooms.setdefault(
        channel_id, {"server_id": channel.server_id, "participants": {}}
    )
    participant = _participant(user, flags)
    room["participants"][user.id] = participant
    voice_hub.user_room[user.id] = channel_id

    snapshot = {
        "channel_id": channel_id,
        "name": channel.name,
        "server_id": channel.server_id,
        "call_id": f"voice:{channel_id}",
        "participants": [dict(p) for p in room["participants"].values()],
    }
    await manager.send_to_user(
        user.id, ws_payload(VOICE_ROOM, snapshot, request_id)
    )

    others = [uid for uid in room["participants"].keys() if uid != user.id]
    if others:
        await manager.send_to_users(
            others,
            ws_payload(
                VOICE_PARTICIPANT_JOIN,
                {"channel_id": channel_id, "participant": dict(participant)},
            ),
        )
    await _broadcast_room_update(channel.server_id, channel_id)


async def _leave_voice(user: models.User, payload: dict, request_id: str):
    removed = voice_hub._remove_locked(user.id)
    if not removed:
        await manager.send_to_user(
            user.id,
            ws_payload(
                VOICE_LEAVE,
                {"success": True, "channel_id": str(payload.get("channel_id") or ""), "noop": True},
                request_id,
            ),
        )
        return
    channel_id, server_id, _participant_data = removed
    await manager.send_to_user(
        user.id,
        ws_payload(VOICE_LEAVE, {"success": True, "channel_id": channel_id}, request_id),
    )
    await _announce_leave(channel_id, server_id, user.id, "left")


async def _update_voice_state(user: models.User, payload: dict, request_id: str):
    channel_id = str(payload.get("channel_id") or voice_hub.user_room.get(user.id) or "")
    if not channel_id or not voice_hub.is_in_room(user.id, channel_id):
        await _error(user, request_id, "FORBIDDEN", "Join the voice channel first")
        return
    room = voice_hub.rooms.get(channel_id)
    if not room:
        return
    participant = room["participants"].get(user.id)
    if not participant:
        return
    if "mic" in payload:
        participant["mic"] = bool(payload.get("mic"))
    if "cam" in payload:
        participant["cam"] = bool(payload.get("cam"))
    if "screen" in payload:
        participant["screen"] = bool(payload.get("screen"))
    others = [uid for uid in room["participants"].keys() if uid != user.id]
    if others:
        await manager.send_to_users(
            others,
            ws_payload(
                VOICE_STATE,
                {
                    "channel_id": channel_id,
                    "user_id": user.id,
                    "mic": participant["mic"],
                    "cam": participant["cam"],
                    "screen": participant["screen"],
                },
            ),
        )


async def _relay_voice_signal(user: models.User, payload: dict, request_id: str):
    channel_id = str(payload.get("channel_id") or "")
    room = voice_hub.rooms.get(channel_id)
    if not room or user.id not in room["participants"]:
        await _error(user, request_id, "FORBIDDEN", "Join the voice channel first")
        return
    to_user_id = str(payload.get("to_user_id") or "")
    if not to_user_id or to_user_id == user.id or to_user_id not in room["participants"]:
        # The peer left a moment ago; signaling can be safely dropped.
        return
    signal = payload.get("signal")
    if not isinstance(signal, dict):
        return
    out = {
        "channel_id": channel_id,
        "call_id": str(payload.get("call_id") or f"voice:{channel_id}"),
        "from_user_id": user.id,
        "from_username": user.username,
        "signal": signal,
    }
    await manager.send_to_user(to_user_id, ws_payload(VOICE_SIGNAL, out))


async def handle_voice_message(
    user: models.User,
    mtype: int,
    payload: dict,
    request_id: str,
    db,
):
    if mtype == VOICE_JOIN:
        await _join_voice(user, payload, request_id, db)
    elif mtype == VOICE_LEAVE:
        await _leave_voice(user, payload, request_id)
    elif mtype == VOICE_STATE:
        await _update_voice_state(user, payload, request_id)
    elif mtype == VOICE_SIGNAL:
        await _relay_voice_signal(user, payload, request_id)


async def leave_all(user_id: str, reason: str = "disconnected", notify_self: bool = False):
    """Remove a user from their current voice room and notify the room."""
    removed = voice_hub._remove_locked(user_id)
    if not removed:
        return
    channel_id, server_id, _participant_data = removed
    if notify_self:
        await manager.send_to_user(
            user_id,
            ws_payload(
                VOICE_PARTICIPANT_LEAVE,
                {"channel_id": channel_id, "user_id": user_id, "reason": reason},
            ),
        )
    await _announce_leave(channel_id, server_id, user_id, reason)


async def clear_channel(channel_id: str, reason: str = "channel_deleted"):
    """Drop everyone from a voice room (used when its channel is deleted)."""
    room = voice_hub.rooms.pop(channel_id, None)
    if not room:
        return
    server_id = room["server_id"]
    user_ids = list(room["participants"].keys())
    for user_id in user_ids:
        voice_hub.user_room.pop(user_id, None)
    for user_id in user_ids:
        await manager.send_to_user(
            user_id,
            ws_payload(
                VOICE_PARTICIPANT_LEAVE,
                {"channel_id": channel_id, "user_id": user_id, "reason": reason},
            ),
        )
    await _broadcast_room_update(server_id, channel_id)


async def clear_server(server_id: str, reason: str = "server_deleted"):
    """Drop everyone from every voice room belonging to a server."""
    channel_ids = [
        channel_id
        for channel_id, room in list(voice_hub.rooms.items())
        if room.get("server_id") == server_id
    ]
    for channel_id in channel_ids:
        await clear_channel(channel_id, reason=reason)
