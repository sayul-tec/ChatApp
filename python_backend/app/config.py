import ipaddress
import os
from pathlib import Path

from .env_loader import EnvConfigError, load_env_file

BASE_DIR = Path(__file__).resolve().parent.parent


class ConfigError(RuntimeError):
    """Raised when required runtime configuration is missing or unsafe."""


# Load local private configuration before reading any process variables.
# Existing OS/service environment variables take precedence.  An explicit
# CHATAPP_ENV_FILE must exist; the default local .env is optional so secrets
# can also be injected through the Windows service/user environment.
def _load_private_env_file() -> None:
    explicit = (os.environ.get("CHATAPP_ENV_FILE") or "").strip()
    env_path = Path(explicit) if explicit else BASE_DIR / ".env"
    try:
        load_env_file(env_path, required=bool(explicit))
    except EnvConfigError as exc:
        raise ConfigError(f"ChatApp configuration error: {exc}") from None


_load_private_env_file()

# Server bind settings. Safe local defaults: loopback only, port 8000.
# LAN or external exposure requires an explicit CHATAPP_HOST override (for
# example 0.0.0.0 or a specific LAN address) plus the approved firewall/TLS
# controls. Invalid values are rejected without echoing them.
def _load_bind_config() -> tuple[str, int]:
    raw_host = (os.environ.get("CHATAPP_HOST") or "127.0.0.1").strip()
    if not raw_host:
        raw_host = "127.0.0.1"
    if raw_host.lower() == "localhost":
        host = "127.0.0.1"
    else:
        try:
            host = str(ipaddress.ip_address(raw_host))
        except ValueError:
            raise ConfigError(
                "CHATAPP_HOST must be a numeric bind address such as 127.0.0.1; "
                "set CHATAPP_HOST=0.0.0.0 only when LAN exposure is explicitly intended."
            ) from None
    raw_port = (os.environ.get("CHATAPP_PORT") or "8000").strip() or "8000"
    try:
        port = int(raw_port)
    except ValueError:
        raise ConfigError("CHATAPP_PORT must be an integer between 1 and 65535.") from None
    if not 1 <= port <= 65535:
        raise ConfigError("CHATAPP_PORT must be an integer between 1 and 65535.")
    return host, port


HOST, PORT = _load_bind_config()

# Security
# JWTs and keyed hashes rely on this secret. It must be supplied externally
# and must not be a known/default value. Never write a real secret here.
_KNOWN_INSECURE_SECRETS = {
    "net_fix_chat_secret_change_me_2026",
    "change_me",
    "change-me",
    "changeme",
    "secret",
    "development",
}
_PLACEHOLDER_PREFIXES = (
    "change_me",
    "change-me",
    "changeme",
    "replace_me",
    "replace-me",
    "replace_with",
    "replace-with",
    "your_",
    "your-",
    "example",
    "placeholder",
    "generate_",
    "generate-",
    "todo",
    "fixme",
)


def _looks_like_placeholder(value: str) -> bool:
    text = (value or "").strip().lower()
    if not text:
        return False
    if text.startswith("<") and text.endswith(">"):
        return True
    return any(text.startswith(prefix) for prefix in _PLACEHOLDER_PREFIXES)


def _load_secret_key() -> str:
    value = (os.environ.get("CHATAPP_SECRET") or "").strip()
    if not value:
        raise ConfigError(
            "CHATAPP_SECRET must be set to a strong random value before starting ChatApp."
        )
    if len(value) < 32 or value.lower() in _KNOWN_INSECURE_SECRETS or _looks_like_placeholder(value):
        raise ConfigError(
            "CHATAPP_SECRET is too weak or is a known default; use at least 32 random characters."
        )
    return value


SECRET_KEY = _load_secret_key()
ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_MINUTES = 60 * 24        # 24 hours
REFRESH_TOKEN_EXPIRE_MINUTES = 60 * 24 * 30  # 30 days

# Database
DATABASE_URL = os.environ.get(
    "CHATAPP_DATABASE_URL",
    f"sqlite:///{BASE_DIR / 'chat.db'}",
)

# Uploads
UPLOAD_DIR = BASE_DIR / "uploads"
UPLOAD_DIR.mkdir(exist_ok=True)
MAX_UPLOAD_SIZE = 25 * 1024 * 1024  # 25 MB

# Anti-raid join throttle.  A single client address may join at most N new
# servers inside the window.  Set either value to 0 to disable the limit.
JOIN_RATE_LIMIT = int(os.environ.get("CHATAPP_JOIN_RATE_LIMIT", "20"))
JOIN_RATE_WINDOW_SECONDS = int(os.environ.get("CHATAPP_JOIN_RATE_WINDOW", "60"))

# Global admins: these usernames act as the owner on every server and unlock
# the admin panel (/api/v1/admin/* and the Admin tab in the web client).
# There are deliberately no built-in global admins; configure trusted accounts
# explicitly with the comma-separated CHATAPP_SUPERADMINS environment variable.
SUPERADMIN_USERNAMES = {
    name.strip()
    for name in os.environ.get("CHATAPP_SUPERADMINS", "").split(",")
    if name.strip()
}

# Dev/testing account that may be deactivated by admins but must never be
# deleted (neither from the admin panel nor through self-service).
UNDELETABLE_USERNAME = os.environ.get("CHATAPP_UNDELETABLE_USERNAME", "net_fix").strip()

# Superadmin-generated one-time login codes (enter on the login screen to sign
# in as the selected account). The code itself is returned only once.
LOGIN_CODE_TTL_MINUTES = min(1440, max(1, int(os.environ.get(
    "CHATAPP_LOGIN_CODE_TTL_MINUTES", "15"))))

# Emailed one-time codes for the "Forgot password?" flow.
PASSWORD_RESET_CODE_TTL_MINUTES = min(60, max(1, int(os.environ.get(
    "CHATAPP_PASSWORD_RESET_TTL_MINUTES", "10"))))

# Email delivery for 2FA login codes and password reset codes (optional).
# Configure through environment variables or the private .env file (see
# .env.example).  SMTP credentials are never logged or passed on command lines.
# Port 465 defaults to implicit TLS; every other port requires STARTTLS.  Both
# modes use a certificate-verifying default TLS context.
def _no_control_chars(name: str, value: str) -> str:
    if any(ch in value for ch in ("\x00", "\r", "\n")):
        raise ConfigError(f"{name} contains invalid control characters.")
    return value


def _load_smtp_config() -> tuple[str, int, str, str, str, str, bool]:
    raw_host = os.environ.get("CHATAPP_SMTP_HOST")
    raw_user = os.environ.get("CHATAPP_SMTP_USER")
    raw_password = os.environ.get("CHATAPP_SMTP_PASSWORD")
    raw_from = os.environ.get("CHATAPP_SMTP_FROM")
    raw_port = os.environ.get("CHATAPP_SMTP_PORT")
    raw_security = os.environ.get("CHATAPP_SMTP_SECURITY")

    host = (raw_host or "").strip()
    user = (raw_user or "").strip()
    password = (raw_password or "").strip().replace(" ", "")
    from_addr = (raw_from or "").strip()
    port_text = (raw_port or "587").strip() or "587"
    security = (raw_security or "").strip().lower()

    # Any supplied SMTP setting means the operator intended to configure mail.
    # Fail closed on partial or invalid configuration rather than silently
    # disabling password recovery/2FA delivery.
    configured = any((
        host,
        user,
        (raw_password or "").strip(),
        from_addr,
        (raw_security or "").strip(),
        (raw_port or "").strip() and (raw_port or "").strip() != "587",
    ))
    if not configured:
        return "", 587, "", "", "", "starttls", False

    if not (host and user and password):
        raise ConfigError(
            "SMTP configuration is partial: set CHATAPP_SMTP_HOST, "
            "CHATAPP_SMTP_USER and CHATAPP_SMTP_PASSWORD together, or unset all SMTP variables."
        )
    for name, value in (
        ("CHATAPP_SMTP_HOST", host),
        ("CHATAPP_SMTP_USER", user),
        ("CHATAPP_SMTP_PASSWORD", password),
        ("CHATAPP_SMTP_FROM", from_addr),
        ("CHATAPP_SMTP_SECURITY", security),
    ):
        if value:
            _no_control_chars(name, value)
    if (
        _looks_like_placeholder(user)
        or _looks_like_placeholder(password)
        or (from_addr and _looks_like_placeholder(from_addr))
    ):
        raise ConfigError(
            "SMTP credentials still contain placeholder values; replace them with real credentials."
        )
    try:
        port = int(port_text)
    except ValueError:
        raise ConfigError("CHATAPP_SMTP_PORT must be an integer between 1 and 65535.") from None
    if not 1 <= port <= 65535:
        raise ConfigError("CHATAPP_SMTP_PORT must be an integer between 1 and 65535.")
    if not security:
        security = "ssl" if port == 465 else "starttls"
    if security not in {"starttls", "ssl"}:
        raise ConfigError("CHATAPP_SMTP_SECURITY must be 'starttls' or 'ssl'.")
    sender = from_addr or user
    _no_control_chars("CHATAPP_SMTP_FROM", sender)
    return host, port, user, password, sender, security, True


(
    SMTP_HOST,
    SMTP_PORT,
    SMTP_USER,
    SMTP_PASSWORD,
    SMTP_FROM,
    SMTP_SECURITY,
    EMAIL_ENABLED,
) = _load_smtp_config()

# Automated tests need to read emailed codes without an SMTP inbox. This is
# deliberately opt-in and must stay off on real servers.
SHOW_2FA_CODES = os.environ.get("CHATAPP_SHOW_2FA_CODES", "").strip().lower() in {
    "1", "true", "yes", "on",
}

# Developer documentation (/docs, /redoc and /openapi.json). Browsers prompt
# for HTTP Basic credentials before showing the API explorer. Documentation is
# disabled unless an operator explicitly supplies a strong password (at least
# 16 characters, not a known/default value). Never commit a real one.
_KNOWN_INSECURE_DOCS_PASSWORDS = {
    "chatapp-docs-2026",
    "docs",
    "password",
    "changeme",
    "change_me",
    "change-me",
}


def _load_docs_password() -> str:
    value = (os.environ.get("CHATAPP_DOCS_PASSWORD") or "").strip()
    if not value:
        return ""
    if len(value) < 16 or value.lower() in _KNOWN_INSECURE_DOCS_PASSWORDS or _looks_like_placeholder(value):
        return ""
    return value


DOCS_USERNAME = os.environ.get("CHATAPP_DOCS_USER", "docs").strip()
DOCS_PASSWORD = _load_docs_password()


def validate_runtime_config() -> None:
    """Re-validate critical runtime settings at application startup."""
    if not SECRET_KEY or len(SECRET_KEY) < 32:
        raise ConfigError(
            "CHATAPP_SECRET must be set to a strong random value before starting ChatApp."
        )
    try:
        ipaddress.ip_address(HOST)
    except ValueError:
        raise ConfigError("CHATAPP_HOST must be a numeric bind address such as 127.0.0.1.") from None
    if not 1 <= int(PORT) <= 65535:
        raise ConfigError("CHATAPP_PORT must be an integer between 1 and 65535.")
    if EMAIL_ENABLED:
        if not (SMTP_HOST and SMTP_USER and SMTP_PASSWORD):
            raise ConfigError(
                "SMTP configuration is incomplete; refusing to start with non-functional email delivery."
            )
        if not 1 <= int(SMTP_PORT) <= 65535:
            raise ConfigError("CHATAPP_SMTP_PORT must be between 1 and 65535.")
        if SMTP_SECURITY not in {"starttls", "ssl"}:
            raise ConfigError("CHATAPP_SMTP_SECURITY must be 'starttls' or 'ssl'.")
        for name, value in (
            ("CHATAPP_SMTP_HOST", SMTP_HOST),
            ("CHATAPP_SMTP_USER", SMTP_USER),
            ("CHATAPP_SMTP_PASSWORD", SMTP_PASSWORD),
            ("CHATAPP_SMTP_FROM", SMTP_FROM),
        ):
            _no_control_chars(name, value)
