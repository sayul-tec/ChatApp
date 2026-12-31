"""Isolated tests for local bind defaults, launcher preflight and lifecycle.

SAFETY: all tests run in subprocesses with temporary env files, temporary SQLite
databases and synthetic credentials. The live chat.db, uploads, backups and
production configuration are never opened or modified.
"""
from __future__ import annotations

import json
import os
import signal
import socket
import sqlite3
import subprocess
import sys
import time
import urllib.request
import uuid
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parent.parent


def _clean_env(tmp_path: Path, env_text: str = "", **extra: str) -> dict[str, str]:
    env = {key: value for key, value in os.environ.items() if not key.startswith("CHATAPP_")}
    env_file = tmp_path / "test.env"
    env_file.write_text(env_text, encoding="utf-8")
    env["CHATAPP_ENV_FILE"] = str(env_file)
    env["CHATAPP_SECRET"] = "local-deployment-test-secret-" + uuid.uuid4().hex
    env.update(extra)
    return env


def _run_python(code: str, env: dict[str, str], timeout: int = 30) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-c", code],
        cwd=str(BACKEND),
        env=env,
        capture_output=True,
        text=True,
        timeout=timeout,
    )


def test_bind_defaults_are_loopback_and_overrides_require_explicit_configuration(tmp_path):
    code = (
        "import json\n"
        "from app import config\n"
        "print(json.dumps({'host': config.HOST, 'port': config.PORT}))\n"
    )
    default_dir = tmp_path / "default"
    default_dir.mkdir()
    default_env = _clean_env(
        default_dir,
        CHATAPP_DATABASE_URL="sqlite:///" + (tmp_path / "default.db").as_posix(),
    )
    result = _run_python(code, default_env)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == {"host": "127.0.0.1", "port": 8000}

    explicit_dir = tmp_path / "explicit"
    explicit_dir.mkdir()
    explicit_env = _clean_env(
        explicit_dir,
        env_text="CHATAPP_HOST=0.0.0.0\nCHATAPP_PORT=8123\n",
        CHATAPP_DATABASE_URL="sqlite:///" + (tmp_path / "explicit.db").as_posix(),
    )
    result = _run_python(code, explicit_env)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == {"host": "0.0.0.0", "port": 8123}

    # Process environment still takes precedence over values in the env file.
    override_env = dict(explicit_env)
    override_env["CHATAPP_HOST"] = "127.0.0.1"
    override_env["CHATAPP_PORT"] = "8124"
    result = _run_python(code, override_env)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == {"host": "127.0.0.1", "port": 8124}


def test_invalid_bind_config_fails_sanitized_without_echoing_values(tmp_path):
    for folder, name, bad_value in (
        ("bad_host", "CHATAPP_HOST", "http://untrusted.invalid"),
        ("bad_port", "CHATAPP_PORT", "70000"),
    ):
        directory = tmp_path / folder
        directory.mkdir()
        env = _clean_env(
            directory,
            CHATAPP_DATABASE_URL="sqlite:///" + (tmp_path / f"{folder}.db").as_posix(),
        )
        env[name] = bad_value
        result = subprocess.run(
            [sys.executable, "-m", "app.launcher"],
            cwd=str(BACKEND),
            env=env,
            capture_output=True,
            text=True,
            timeout=30,
        )
        output = result.stdout + result.stderr
        assert result.returncode == 2
        assert name in output
        assert bad_value not in output
        assert "Traceback" not in output


def test_web_client_sends_device_token_in_header_not_url():
    app_js = (BACKEND / "web" / "app.js").read_text(encoding="utf-8")
    assert "/auth/devices?current_token=" not in app_js
    assert "X-ChatApp-Device-Token" in app_js
    assert 'api("/auth/devices", {' in app_js


def test_launcher_missing_secret_is_sanitized(tmp_path):
    env = _clean_env(
        tmp_path,
        CHATAPP_DATABASE_URL="sqlite:///" + (tmp_path / "missing-secret.db").as_posix(),
    )
    env.pop("CHATAPP_SECRET", None)
    result = subprocess.run(
        [sys.executable, "-m", "app.launcher"],
        cwd=str(BACKEND),
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 2
    assert "CHATAPP_SECRET" in (result.stdout + result.stderr)
    assert "Traceback" not in (result.stdout + result.stderr)


def test_launcher_fails_closed_on_outdated_database_without_modifying_or_leaking(tmp_path):
    db_path = tmp_path / "outdated.db"
    with sqlite3.connect(db_path) as con:
        con.execute("CREATE TABLE legacy_only (id INTEGER PRIMARY KEY)")
        con.commit()
    before = db_path.read_bytes()
    env = _clean_env(
        tmp_path,
        CHATAPP_DATABASE_URL="sqlite:///" + db_path.as_posix(),
        CHATAPP_HOST="127.0.0.1",
        CHATAPP_PORT=str(_free_loopback_port()),
    )
    result = subprocess.run(
        [sys.executable, "-m", "app.launcher"],
        cwd=str(BACKEND),
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )
    output = result.stdout + result.stderr
    assert result.returncode == 1
    assert "startup aborted without modifying it" in output
    assert "python -m app.db_migrate" in output
    assert "Traceback" not in output
    assert env["CHATAPP_SECRET"] not in output
    assert db_path.read_bytes() == before


def _free_loopback_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@pytest.mark.skipif(os.name != "nt", reason="Windows named-mutex and console-signal lifecycle test")
def test_launcher_serves_health_refuses_duplicate_and_shuts_down_cleanly(tmp_path):
    port = _free_loopback_port()
    env = _clean_env(
        tmp_path,
        CHATAPP_DATABASE_URL="sqlite:///" + (tmp_path / "fresh.db").as_posix(),
        CHATAPP_HOST="127.0.0.1",
        CHATAPP_PORT=str(port),
    )
    proc = subprocess.Popen(
        [sys.executable, "-m", "app.launcher"],
        cwd=str(BACKEND),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        creationflags=subprocess.CREATE_NEW_PROCESS_GROUP,
    )
    try:
        health = None
        deadline = time.monotonic() + 25
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                break
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/v1/health", timeout=2) as resp:
                    if resp.status == 200:
                        health = json.loads(resp.read().decode("utf-8"))
                        break
            except Exception:
                time.sleep(0.25)
        assert health == {"status": "ok", "service": "ChatApp", "version": "1.0.0"}, (
            "launcher failed to become healthy; "
            + (proc.communicate(timeout=5)[1] if proc.poll() is not None else "still running")
        )

        duplicate = subprocess.run(
            [sys.executable, "-m", "app.launcher"],
            cwd=str(BACKEND),
            env=env,
            capture_output=True,
            text=True,
            timeout=30,
        )
        duplicate_output = duplicate.stdout + duplicate.stderr
        assert duplicate.returncode == 1
        assert "already running" in duplicate_output
        assert "Traceback" not in duplicate_output
        # First instance is still healthy after duplicate was refused.
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/v1/health", timeout=3) as resp:
            assert resp.status == 200

        proc.send_signal(signal.CTRL_BREAK_EVENT)
        stdout, stderr = proc.communicate(timeout=20)
        combined = stdout + stderr
        assert proc.returncode == 0, combined[-2000:]
        assert "Application shutdown complete" in combined
        assert "Finished server process" in combined
        assert env["CHATAPP_SECRET"] not in combined
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            assert sock.connect_ex(("127.0.0.1", port)) != 0
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.communicate(timeout=10)
