"""Log redaction for credentials that could appear in access/server logs.

WebSocket tickets now travel in ``Sec-WebSocket-Protocol`` rather than a URL
query string, but defense-in-depth redaction is still installed for uvicorn,
Starlette and common library loggers.  Operators must also configure their
reverse proxy/access-log pipeline with equivalent redaction rules.
"""
from __future__ import annotations

import logging
import re

REDACTED = "[REDACTED]"

_QUERY_SECRET_RE = re.compile(
    r"(?i)([?&](?:ticket|token|access_token|refresh_token|id_token|current_token|"
    r"device_token|trusted_token|code|key|secret|password)=)"
    r"([^&\s'\"<>]+)"
)
_BEARER_RE = re.compile(r"(?i)\b(Bearer\s+)[A-Za-z0-9._~+/=-]+")
_BASIC_RE = re.compile(r"(?i)\b(Basic\s+)[A-Za-z0-9+/=]+")
_JSON_SECRET_RE = re.compile(
    r'(?i)("(?:ticket|token|access_token|refresh_token|id_token|current_token|'
    r'device_token|trusted_token|temp_token|password|secret|code|'
    r'api_key|apikey|smtp_password|smtp_user|docs_password)"\s*:\s*")([^"]*)(")'
)
_SECRET_ASSIGNMENT_RE = re.compile(
    r"(?i)(\b[A-Z0-9_.-]*(?:PASSWORD|PASSWD|PWD|SECRET|TOKEN|API_KEY|PRIVATE_KEY|"
    r"SMTP_USER|SMTP_PASSWORD|DOCS_USER|DOCS_PASSWORD)[A-Z0-9_.-]*\s*[:=]\s*)"
    r"(['\"]?)([^'\",;\s]+)(\2)"
)
_URL_USERINFO_RE = re.compile(
    r"(?i)(\b[a-z][a-z0-9+.-]*://)([^/\s:@]+):([^@\s/]+)@"
)
_WS_SUBPROTOCOL_RE = re.compile(r"(?i)(chatapp\.v1\.)[A-Za-z0-9._~+/=-]+")

_REGISTERED_SECRETS: set[str] = set()


def register_redaction_secrets(values) -> None:
    """Register exact secret values that must never appear in log output."""
    for value in values or ():
        if isinstance(value, str):
            item = value.strip()
            if len(item) >= 4:
                _REGISTERED_SECRETS.add(item)


def redact_sensitive_text(
    text,
    *,
    extra_secrets=(),
    extra_emails=(),
) -> str:
    """Redact known credentials, secrets and token patterns from text.

    ``extra_secrets``/``extra_emails`` are useful when formatting an exception
    for a particular operation (for example an SMTP recipient or password).
    """
    value = str(text or "")
    secrets: list[str] = []
    for item in tuple(_REGISTERED_SECRETS) + tuple(extra_secrets or ()) + tuple(extra_emails or ()):
        if isinstance(item, str):
            stripped = item.strip()
            if len(stripped) >= 3 and stripped not in secrets:
                secrets.append(stripped)
    for item in sorted(secrets, key=len, reverse=True):
        value = value.replace(item, REDACTED)
    value = _URL_USERINFO_RE.sub(lambda m: m.group(1) + REDACTED + "@", value)
    value = _QUERY_SECRET_RE.sub(lambda m: m.group(1) + REDACTED, value)
    value = _JSON_SECRET_RE.sub(lambda m: m.group(1) + REDACTED + m.group(3), value)
    value = _SECRET_ASSIGNMENT_RE.sub(
        lambda m: m.group(1) + m.group(2) + REDACTED + m.group(4), value
    )
    value = _BEARER_RE.sub(lambda m: m.group(1) + REDACTED, value)
    value = _BASIC_RE.sub(lambda m: m.group(1) + REDACTED, value)
    value = _WS_SUBPROTOCOL_RE.sub(lambda m: m.group(1) + REDACTED, value)
    return value


def redact_log_text(text) -> str:
    """Redact known token/query/auth/credential patterns from a log message."""
    return redact_sensitive_text(text)


class SensitiveLogFilter(logging.Filter):
    """Logging filter that formats and scrubs a record before handlers see it."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage()
        except Exception:
            message = str(record.msg)
        redacted = redact_sensitive_text(message)
        if redacted != message:
            record.msg = redacted
            record.args = ()
        if record.exc_text:
            record.exc_text = redact_sensitive_text(record.exc_text)
        elif record.exc_info:
            try:
                record.exc_text = redact_sensitive_text(
                    logging.Formatter().formatException(record.exc_info)
                )
            except Exception:
                pass
        return True


_FILTER = SensitiveLogFilter()
_INSTALLED = False


def install_log_redaction() -> None:
    """Attach the redaction filter to root/uvicorn/library loggers and handlers."""
    global _INSTALLED
    # Register actual configured credentials so even unexpected log messages
    # that contain them verbatim are scrubbed.
    try:
        from . import config
        register_redaction_secrets((
            config.SECRET_KEY,
            config.SMTP_PASSWORD,
            config.SMTP_USER,
            config.DOCS_PASSWORD,
        ))
    except Exception:
        pass
    names = (
        "", "uvicorn", "uvicorn.access", "uvicorn.error", "websockets",
        "websockets.server", "httpx", "httpcore", "fastapi", "chatapp.email",
    )
    loggers: list[logging.Logger] = [logging.getLogger(name) for name in names]
    for item in list(logging.root.manager.loggerDict.values()):
        if isinstance(item, logging.Logger):
            loggers.append(item)
    for logger in loggers:
        if _FILTER not in logger.filters:
            logger.addFilter(_FILTER)
        for handler in logger.handlers:
            if _FILTER not in handler.filters:
                handler.addFilter(_FILTER)
    _INSTALLED = True
