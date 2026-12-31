"""Email delivery for 2FA login codes and password reset codes.

Configure SMTP through environment variables or the private local ``.env``
file (see ``.env.example``).  Credentials are never logged, printed, or passed
on command lines.  Both STARTTLS and implicit TLS use a default TLS context
with certificate and hostname verification enabled.
"""
from __future__ import annotations

import logging
import smtplib
import ssl
from email.message import EmailMessage

from .config import (
    EMAIL_ENABLED,
    SMTP_FROM,
    SMTP_HOST,
    SMTP_PASSWORD,
    SMTP_PORT,
    SMTP_SECURITY,
    SMTP_USER,
)
from .log_redaction import redact_sensitive_text, register_redaction_secrets

logger = logging.getLogger("chatapp.email")
register_redaction_secrets((SMTP_PASSWORD, SMTP_USER))


def _tls_context() -> ssl.SSLContext:
    """Return a TLS context that verifies the SMTP server certificate."""
    context = ssl.create_default_context()
    context.check_hostname = True
    context.verify_mode = ssl.CERT_REQUIRED
    return context


def _safe_exception(exc: Exception, sensitive_values=()) -> str:
    raw = f"{type(exc).__name__}: {exc}"
    return redact_sensitive_text(raw, extra_secrets=sensitive_values)


def _deliver(
    message: EmailMessage,
    *,
    flow: str,
    to_email: str,
    code: str,
) -> bool:
    if not EMAIL_ENABLED:
        # Never log/print the recipient or verification code.  Isolated test
        # environments that need the code opt in via CHATAPP_SHOW_2FA_CODES.
        logger.warning("Email delivery is not configured; %s email was not sent.", flow)
        return False

    try:
        context = _tls_context()
        if SMTP_SECURITY == "ssl":
            with smtplib.SMTP_SSL(
                SMTP_HOST, SMTP_PORT, timeout=15, context=context
            ) as smtp:
                smtp.login(SMTP_USER, SMTP_PASSWORD)
                smtp.send_message(message)
        elif SMTP_SECURITY == "starttls":
            with smtplib.SMTP(SMTP_HOST, SMTP_PORT, timeout=15) as smtp:
                smtp.starttls(context=context)
                smtp.login(SMTP_USER, SMTP_PASSWORD)
                smtp.send_message(message)
        else:
            raise RuntimeError("Unsupported SMTP security mode")
        return True
    except Exception as exc:  # noqa: BLE001 — never let email failure 500 login/reset
        safe_error = _safe_exception(
            exc, (SMTP_PASSWORD, SMTP_USER, to_email, code)
        )
        logger.error("Email delivery failed while sending %s: %s", flow, safe_error)
        return False


def send_login_code(to_email: str, code: str) -> bool:
    """Email a 2FA code. Returns True only when it was actually delivered."""
    message = EmailMessage()
    message["Subject"] = f"ChatApp login code: {code}"
    message["From"] = SMTP_FROM
    message["To"] = to_email
    message.set_content(
        f"Your ChatApp login code is: {code}\n\n"
        "It expires in 5 minutes. If you did not try to sign in, "
        "change your password right away."
    )
    return _deliver(
        message, flow="2FA login code", to_email=to_email, code=code
    )


def send_password_reset_code(to_email: str, code: str, ttl_minutes: int = 10) -> bool:
    """Email a one-time password reset code. Returns True only when delivered."""
    message = EmailMessage()
    message["Subject"] = f"ChatApp password reset code: {code}"
    message["From"] = SMTP_FROM
    message["To"] = to_email
    message.set_content(
        f"Your ChatApp password reset code is: {code}\n\n"
        f"It expires in {ttl_minutes} minutes and can only be used once.\n"
        "If you did not ask to reset your password, you can ignore this email — "
        "your password has not been changed."
    )
    return _deliver(
        message, flow="password reset code", to_email=to_email, code=code
    )
