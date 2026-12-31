"""Admin-controlled live events.

Two events are supported:

* ``songs`` - a YouTube video or playlist that plays on every connected client.
  The state (what is playing, whether it repeats) is persisted so clients that
  reload can re-join, and broadcast over WebSocket whenever it changes.
* ``rickroll`` - a one-shot overlay that opens the Rick Astley video on every
  connected client.

WebSocket message types are additive: 820 (event state) and 821 (rickroll
command). Older desktop clients simply ignore unknown types.
"""
import json
import re
import threading
from datetime import datetime, timezone
from urllib.parse import parse_qs, urlparse

from .config import BASE_DIR

EVENT_STATE = 820
EVENT_RICKROLL = 821
RICKROLL_VIDEO_ID = "dQw4w9WgXcQ"

STATE_FILE = BASE_DIR / "events_state.json"
_lock = threading.RLock()
_state = None

_VIDEO_ID = re.compile(r"^[A-Za-z0-9_-]{11}$")
_PLAYLIST_ID = re.compile(r"^[A-Za-z0-9_-]{12,64}$")

_YT_HOSTS = {
    "youtube.com", "m.youtube.com", "music.youtube.com", "youtu.be",
    "youtube-nocookie.com",
}


def now_iso() -> str:
    """UTC timestamp in the same shape the rest of the API uses."""
    now = datetime.now(timezone.utc)
    return now.strftime("%Y-%m-%dT%H:%M:%S.") + f"{now.microsecond // 1000:03d}Z"


def _default_state() -> dict:
    return {
        "songs": {
            "enabled": False,
            "kind": "",
            "id": "",
            "repeat": False,
            "started_at": "",
            "started_by": "",
        }
    }


def _load() -> dict:
    global _state
    if _state is not None:
        return _state
    state = _default_state()
    try:
        raw = json.loads(STATE_FILE.read_text(encoding="utf-8"))
        songs = raw.get("songs") if isinstance(raw, dict) else None
        if isinstance(songs, dict):
            for key in ("enabled", "kind", "id", "repeat", "started_at", "started_by"):
                if key in songs:
                    state["songs"][key] = songs[key]
    except (OSError, ValueError):
        pass
    _state = state
    return _state


def _save() -> None:
    try:
        tmp = STATE_FILE.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(_state, indent=2), encoding="utf-8")
        tmp.replace(STATE_FILE)
    except OSError:
        pass


def get_state() -> dict:
    with _lock:
        return json.loads(json.dumps(_load()))


def start_songs(kind: str, video_id: str, repeat: bool, started_by: str) -> dict:
    with _lock:
        songs = _load()["songs"]
        songs.update({
            "enabled": True,
            "kind": kind,
            "id": video_id,
            "repeat": bool(repeat),
            "started_at": now_iso(),
            "started_by": started_by or "",
        })
        _save()
        return get_state()


def stop_songs() -> dict:
    with _lock:
        songs = _load()["songs"]
        songs.update({"enabled": False, "started_at": "", "started_by": ""})
        _save()
        return get_state()


def reset_state() -> dict:
    """Clear every live event (used by the developer lab)."""
    global _state
    with _lock:
        _state = _default_state()
        _save()
        return get_state()


def parse_youtube_source(raw: str) -> tuple[str, str]:
    """Turn a YouTube URL or bare ID into ``("video"|"playlist", id)``."""
    text = (raw or "").strip()
    if not text:
        raise ValueError("Paste a YouTube video or playlist link")

    # Bare IDs (no scheme / path / query).
    if "://" not in text and "/" not in text and "?" not in text:
        if _VIDEO_ID.fullmatch(text):
            return "video", text
        if _PLAYLIST_ID.fullmatch(text):
            return "playlist", text
        raise ValueError("That doesn't look like a YouTube ID")

    url = urlparse(text if "://" in text else "https://" + text)
    host = (url.hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    if host not in _YT_HOSTS:
        raise ValueError("That doesn't look like a YouTube link")

    query = parse_qs(url.query)

    parts = [p for p in url.path.split("/") if p]
    if host == "youtu.be" and parts:
        video = parts[0]
        if _VIDEO_ID.fullmatch(video):
            return "video", video
    if len(parts) > 1 and parts[0] in ("embed", "shorts", "live", "v"):
        video = parts[1]
        if _VIDEO_ID.fullmatch(video):
            return "video", video

    # A watch link with both v= and list= must stay a single video. The list
    # parameter makes YouTube's embed pick the playlist's first item instead,
    # which used to start a second video on every event.
    video = (query.get("v") or [""])[0]
    if _VIDEO_ID.fullmatch(video):
        return "video", video

    # Only links without a specific video fall back to the playlist.
    if "list" in query:
        playlist = (query.get("list") or [""])[0]
        if _PLAYLIST_ID.fullmatch(playlist):
            return "playlist", playlist

    raise ValueError("Couldn't find a video or playlist in that link")
