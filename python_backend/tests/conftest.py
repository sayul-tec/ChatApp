"""Shared pytest isolation for authentication abuse counters.

Every test runs against throwaway/test databases.  Clearing the shared limiter
table between tests keeps one test's deliberate brute-force attempts from
changing the starting state of the next test, while production behavior stays
fully persistent inside each test.
"""
from __future__ import annotations

import os
import tempfile
from pathlib import Path

import pytest
from sqlalchemy import inspect, text

# Tests must never load the developer/production .env or inherit production
# secrets/database URLs from the environment.  Point config at an empty temp
# env file and clear sensitive variables before test modules import app code.
_TEST_ENV_DIR = Path(tempfile.mkdtemp(prefix="chatapp-test-env-"))
_TEST_ENV_FILE = _TEST_ENV_DIR / "empty.env"
_TEST_ENV_FILE.write_text("", encoding="utf-8")
os.environ["CHATAPP_ENV_FILE"] = str(_TEST_ENV_FILE)
for _name in (
    "CHATAPP_SECRET",
    "CHATAPP_DATABASE_URL",
    "CHATAPP_SMTP_HOST",
    "CHATAPP_SMTP_PORT",
    "CHATAPP_SMTP_USER",
    "CHATAPP_SMTP_PASSWORD",
    "CHATAPP_SMTP_FROM",
    "CHATAPP_SMTP_SECURITY",
    "CHATAPP_DOCS_USER",
    "CHATAPP_DOCS_PASSWORD",
    "CHATAPP_MODULE_KEY",
    "CHATAPP_SHOW_2FA_CODES",
    "CHATAPP_SUPERADMINS",
):
    os.environ.pop(_name, None)


def _clear_shared_rate_limits() -> None:
    try:
        from app import auth_abuse
        from app.database import engine
    except Exception:
        return
    try:
        if auth_abuse.TABLE_NAME not in inspect(engine).get_table_names():
            return
        with engine.begin() as connection:
            connection.execute(text(f"DELETE FROM {auth_abuse.TABLE_NAME}"))
    except Exception:
        # Isolation/schema setup is owned by the tests themselves; never mask
        # the actual test failure with fixture cleanup noise.
        return


@pytest.fixture(autouse=True)
def reset_auth_abuse_state():
    _clear_shared_rate_limits()
    yield
    _clear_shared_rate_limits()
