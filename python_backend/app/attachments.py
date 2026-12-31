"""Shared helpers for message attachments.

The REST and WebSocket paths both accept a single legacy ``attachment`` object
and the newer ``attachments`` list.  Keeping the validation in one place means
a client cannot attach arbitrary remote URLs to a message.
"""
from sqlalchemy.orm import Session

from . import models

MAX_ATTACHMENTS = 10
MAX_DURATION_SECONDS = 24 * 60 * 60


def _allowed_upload_url(url: str) -> bool:
    """Only accept stored upload URLs from this app (no remote/script/traversal URLs)."""
    from . import config
    base = (getattr(config, "UPLOAD_BASE_URL", "") or "").rstrip("/")
    if not url or len(url) > 512 or any(ch in url for ch in ("\\", "\x00")) or any(ord(ch) < 0x20 for ch in url):
        return False
    if any(ch in url for ch in ("?", "#")) or ".." in url:
        return False
    name = ""
    if url.startswith("/uploads/"):
        name = url[len("/uploads/"):]
    elif base and url.startswith(base + "/uploads/"):
        name = url[len(base + "/uploads/"):]
    if not name or "/" in name or not all(ch.isalnum() or ch in "._-" for ch in name):
        return False
    return not name.startswith(".")



def _clean_attachment(attach) -> dict | None:
    if not isinstance(attach, dict):
        return None
    url = str(attach.get("url") or "").strip()
    if not _allowed_upload_url(url):
        return None
    try:
        size = max(0, int(attach.get("size") or 0))
    except (TypeError, ValueError):
        size = 0
    try:
        duration = float(attach.get("duration") or 0)
    except (TypeError, ValueError):
        duration = 0.0
    duration = max(0.0, min(duration, MAX_DURATION_SECONDS))
    raw_ct = str(attach.get("content_type") or "application/octet-stream").strip().lower()
    allowed_ct = {"image/png", "image/jpeg", "image/gif", "image/webp", "image/bmp",
                  "video/mp4", "video/webm", "video/quicktime", "video/x-m4v", "video/ogg",
                  "audio/mpeg", "audio/wav", "audio/mp4", "audio/flac", "audio/ogg", "audio/aac",
                  "text/plain; charset=utf-8", "text/markdown; charset=utf-8", "text/csv; charset=utf-8",
                  "application/json", "application/pdf", "application/zip", "application/gzip",
                  "application/x-tar", "application/x-7z-compressed", "application/vnd.rar",
                  "application/octet-stream"}
    content_type = raw_ct if raw_ct in allowed_ct else "application/octet-stream"
    return {
        "url": url[:512],
        "filename": str(attach.get("filename") or "file")[:255],
        "size": size,
        "content_type": content_type,
        "duration": round(duration, 2),
    }


def collect_attachments(payload: dict) -> list[dict]:
    """Return the cleaned attachment list from a message payload.

    ``attachments`` wins when present; otherwise the legacy singular
    ``attachment`` field is accepted.  Invalid/remote URLs are ignored.
    """
    raw = payload.get("attachments")
    if not isinstance(raw, list):
        raw = [payload.get("attachment")] if payload.get("attachment") else []
    result: list[dict] = []
    for item in raw[:MAX_ATTACHMENTS]:
        clean = _clean_attachment(item)
        if clean:
            result.append(clean)
    return result


def store_attachments(db: Session, message_id: str, attachments: list[dict]) -> int:
    """Persist already-validated attachment metadata for a message."""
    count = 0
    for a in attachments[:MAX_ATTACHMENTS]:
        db.add(models.Attachment(
            message_id=message_id,
            filename=a["filename"],
            url=a["url"],
            size=a["size"],
            content_type=a["content_type"],
            duration=a.get("duration", 0.0),
        ))
        count += 1
    if count:
        db.commit()
    return count
