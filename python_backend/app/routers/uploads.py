"""Safe chat uploads: verified passive images/media, everything else attachment-only.

Active browser formats (HTML, SVG, XML, JavaScript, executables/scripts) are
rejected. Stored files use a canonical random name and extension derived from
the validated content, never from untrusted filename text.
"""
from __future__ import annotations

import io
import re
import secrets

from fastapi import APIRouter, Depends, HTTPException, UploadFile, File, Form, status

from ..config import UPLOAD_DIR
from ..deps import get_current_user
from .. import models

try:  # Pillow is available in the project environment; fail closed if absent.
    from PIL import Image
except Exception:  # pragma: no cover
    Image = None

router = APIRouter(prefix="/uploads", tags=["uploads"])

MAX_ATTACHMENT_BYTES = 10 * 1024 * 1024  # 10 MB

# Pillow format -> canonical suffix/content type for verified raster images.
IMAGE_FORMATS = {
    "PNG": (".png", "image/png"),
    "JPEG": (".jpg", "image/jpeg"),
    "GIF": (".gif", "image/gif"),
    "WEBP": (".webp", "image/webp"),
    "BMP": (".bmp", "image/bmp"),
}
IMAGE_SUFFIXES = {suffix: ctype for suffix, ctype in IMAGE_FORMATS.values()}

# Passive media that may be displayed inline with a strict sandbox CSP.
MEDIA_TYPES = {
    ".mp4": "video/mp4",
    ".webm": "video/webm",
    ".mov": "video/quicktime",
    ".m4v": "video/x-m4v",
    ".ogv": "video/ogg",
    ".mp3": "audio/mpeg",
    ".wav": "audio/wav",
    ".m4a": "audio/mp4",
    ".flac": "audio/flac",
    ".ogg": "audio/ogg",
    ".oga": "audio/ogg",
    ".opus": "audio/ogg",
    ".aac": "audio/aac",
}

# Passive document/archive types are always served as attachments.
DOCUMENT_TYPES = {
    ".txt": "text/plain; charset=utf-8",
    ".md": "text/markdown; charset=utf-8",
    ".csv": "text/csv; charset=utf-8",
    ".json": "application/json",
    ".pdf": "application/pdf",
    ".zip": "application/zip",
    ".gz": "application/gzip",
    ".tar": "application/x-tar",
    ".7z": "application/x-7z-compressed",
    ".rar": "application/vnd.rar",
    ".doc": "application/msword",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".xls": "application/vnd.ms-excel",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".ppt": "application/vnd.ms-powerpoint",
    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    ".odt": "application/vnd.oasis.opendocument.text",
    ".ods": "application/vnd.oasis.opendocument.spreadsheet",
    ".odp": "application/vnd.oasis.opendocument.presentation",
    ".rtf": "application/rtf",
    ".epub": "application/epub+zip",
}

# Upscaled extension list blocked even when supplied with a benign MIME type.
DANGEROUS_EXTENSIONS = {
    "html", "htm", "xhtml", "xht", "shtml", "mhtml", "mht", "svg", "svgz",
    "xml", "xsl", "xslt", "xsd", "dtd", "js", "mjs", "cjs", "jsx", "ts", "tsx",
    "wasm", "wat", "swf", "fla", "php", "php3", "php4", "php5", "phtml", "phar",
    "jsp", "jspx", "asp", "aspx", "ashx", "asmx", "cshtml", "vbhtml", "py",
    "pyw", "rb", "pl", "pm", "lua", "sh", "bash", "zsh", "fish", "bat", "cmd",
    "com", "exe", "dll", "sys", "scr", "msi", "msp", "mst", "cpl", "hta", "hpc",
    "hcw", "gadget", "ps1", "psm1", "psd1", "ps1xml", "psc1", "ps2", "vbs",
    "vbe", "wsf", "wsh", "wsc", "jar", "jnlp", "class", "reg", "inf", "ins",
    "isp", "lnk", "url", "scf", "pif", "gadget", "application", "appref-ms",
    "desktop", "theme", "themepack", "xpi", "crx", "user", "jsxbin",
}

_ACTIVE_CONTENT_RE = re.compile(
    rb"<\s*(?:!doctype\s+html|html|head|body|script|svg|math|iframe|frame|"
    rb"object|embed|applet|meta|link|base|form|style|\?xml|!--)|"
    rb"<\?php|<%|javascript\s*:|vbscript\s*:|data\s*:\s*text/html",
    re.IGNORECASE,
)


def _basename(filename: str) -> str:
    name = (filename or "file").split("\\")[-1].split("/")[-1]
    name = "".join(ch for ch in name if ch.isprintable() and ch not in "\r\n\t")
    return name[:200] or "file"


def _suffix(filename: str) -> str:
    name = _basename(filename)
    if "." not in name:
        return ""
    return "." + name.rsplit(".", 1)[1].lower()


def _has_active_content(data: bytes) -> bool:
    head = data[:131072]
    if head.startswith(b"\xef\xbb\xbf"):
        head = head[3:]
    head = head.lstrip()
    if _ACTIVE_CONTENT_RE.search(head):
        return True
    # Also scan a leading UTF-16 representation of markup.
    if head.startswith((b"\xff\xfe", b"\xfe\xff")):
        try:
            decoded = head.decode("utf-16", "ignore").lstrip()
        except Exception:
            decoded = ""
        if _ACTIVE_CONTENT_RE.search(decoded.encode("utf-8", "ignore")):
            return True
    return False


def validate_upload_bytes(filename: str, data: bytes,
                          declared_type: str = "",
                          max_bytes: int = MAX_ATTACHMENT_BYTES) -> dict:
    """Validate bytes, returning canonical storage metadata.

    Raises HTTPException(415) for active/script-like uploads and (400) for
    empty/oversized files. Image bytes must actually decode as an allowed
    raster format via Pillow; SVG is never accepted.
    """
    if not data:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Empty file")
    if len(data) > max_bytes:
        max_mb = max(1, max_bytes // (1024 * 1024))
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                            detail=f"File is too large (max {max_mb} MB)")

    original = _basename(filename)
    suffix = _suffix(original)
    declared = (declared_type or "").split(";")[0].strip().lower()
    ext_no_dot = suffix[1:] if suffix.startswith(".") else ""
    name_parts = original.lower().split(".")[1:]
    if ext_no_dot in DANGEROUS_EXTENSIONS or suffix in {".svg", ".svgz"} or any(
        part in DANGEROUS_EXTENSIONS for part in name_parts
    ):
        raise HTTPException(status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
                            detail="This file type is not allowed")
    if declared in {"image/svg+xml", "image/svg", "text/html", "application/xhtml+xml",
                    "text/xml", "application/xml", "text/javascript",
                    "application/javascript", "application/ecmascript",
                    "text/ecmascript", "application/x-shockwave-flash"}:
        raise HTTPException(status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
                            detail="This file type is not allowed")
    # If the upload looks like an image by extension or declared MIME type,
    # require it to decode as a supported raster image and use its real type.
    # Verified raster images are opaque binary data: scanning compressed image
    # bytes or text metadata for HTML-like substrings gives false positives
    # (for example, PNG IDAT bytes or a tEXt comment containing "<script").
    # Disguised markup fails raster decoding here, and canonical names plus the
    # hardened serving headers (image/*, nosniff, sandbox CSP) keep images inert.
    image_exts = set(IMAGE_SUFFIXES) | {".jpeg", ".jpe", ".jfif", ".svg", ".svgz"}
    looks_image = declared.startswith("image/") or suffix in image_exts
    if looks_image:
        if Image is None:
            raise HTTPException(status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
                                detail="Image validation unavailable")
        try:
            with Image.open(io.BytesIO(data)) as img:
                fmt = (img.format or "").upper()
                img.verify()
        except Exception:
            raise HTTPException(status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
                                detail="Invalid or unsupported image file")
        if fmt not in IMAGE_FORMATS:
            raise HTTPException(status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
                                detail="Unsupported image format")
        canonical_suffix, canonical_type = IMAGE_FORMATS[fmt]
        return {
            "suffix": canonical_suffix,
            "content_type": canonical_type,
            "filename": original,
            "inline_kind": "image",
        }

    if _has_active_content(data):
        raise HTTPException(status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
                            detail="Active HTML/XML/script content is not allowed")

    if suffix in MEDIA_TYPES:
        return {
            "suffix": suffix,
            "content_type": MEDIA_TYPES[suffix],
            "filename": original,
            "inline_kind": "media",
        }
    if suffix in DOCUMENT_TYPES:
        return {
            "suffix": suffix,
            "content_type": DOCUMENT_TYPES[suffix],
            "filename": original,
            "inline_kind": "attachment",
        }
    # Unknown but non-active extension: store with a neutral .bin suffix and
    # force an attachment download.
    return {
        "suffix": ".bin",
        "content_type": "application/octet-stream",
        "filename": original,
        "inline_kind": "attachment",
    }


def is_valid_stored_image(path) -> bool:
    """Re-check legacy/current image bytes before serving them inline."""
    if Image is None:
        return False
    try:
        with Image.open(path) as img:
            fmt = (img.format or "").upper()
            img.verify()
        return fmt in IMAGE_FORMATS
    except Exception:
        return False


@router.post("/attachment")
async def upload_attachment(
    file: UploadFile = File(...),
    duration: float = Form(0.0),
    user: models.User = Depends(get_current_user),
):
    """Store a validated file and return attachment metadata."""
    data = await file.read(MAX_ATTACHMENT_BYTES + 1)
    info = validate_upload_bytes(file.filename or "file", data, file.content_type or "")
    stored = secrets.token_hex(12) + info["suffix"]
    (UPLOAD_DIR / stored).write_bytes(data)
    try:
        duration = max(0.0, min(float(duration or 0), 24 * 60 * 60))
    except (TypeError, ValueError):
        duration = 0.0
    return {
        "url": f"/uploads/{stored}",
        "filename": info["filename"],
        "size": len(data),
        "content_type": info["content_type"],
        "duration": round(duration, 2),
    }
