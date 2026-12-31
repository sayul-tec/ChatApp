"""Safe local server launcher for ChatApp.

The launcher validates configuration and the existing database schema before
binding a socket, refuses a second local instance on the same port, and emits
only sanitized diagnostics (never environment values or tracebacks).  It binds
the host/port configured in ``app.config`` (default ``127.0.0.1:8000``) and
lets Uvicorn perform a graceful Ctrl+C / shutdown without re-raising the
captured termination signal.
"""
from __future__ import annotations

import contextlib
import ctypes
import os
import signal
import sys
import threading


class _SingleInstanceLock:
    """Process-lifetime Windows named mutex; released automatically on exit."""

    def __init__(self, port: int) -> None:
        self._port = int(port)
        self._handle = None

    def acquire(self) -> bool:
        if os.name != "nt":
            return True
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        create_mutex = kernel32.CreateMutexW
        create_mutex.argtypes = [ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p]
        create_mutex.restype = ctypes.c_void_p
        handle = create_mutex(None, False, f"Local\\ChatAppLocalServer-{self._port}")
        if not handle:
            raise OSError("could not create the local single-instance lock")
        if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
            kernel32.CloseHandle(handle)
            return False
        self._handle = handle
        return True

    def release(self) -> None:
        if self._handle is None or os.name != "nt":
            return
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CloseHandle(self._handle)
        self._handle = None


def _load_config():
    from . import config  # Imported lazily so ConfigError can be caught below.

    return config


def _display_host(host: str) -> str:
    if host in {"0.0.0.0", "::"}:
        return "127.0.0.1" if host == "0.0.0.0" else "::1"
    return host


def _format_http_host(host: str) -> str:
    return f"[{host}]" if ":" in host and not host.startswith("[") else host


def _preflight_database() -> None:
    from .database import init_db

    # Creates a schema only for a completely empty/new database. Existing
    # databases are verified read-only and outdated schemas fail closed.
    init_db()


def _run_server(host: str, port: int) -> int:
    import uvicorn

    class _LocalServer(uvicorn.Server):
        @contextlib.contextmanager
        def capture_signals(self):
            # Same graceful shutdown as Uvicorn, but do not re-raise the
            # captured signal at exit (which otherwise yields a nonzero code).
            if threading.current_thread() is not threading.main_thread():
                yield
                return
            handled = [signal.SIGINT, signal.SIGTERM]
            sigbreak = getattr(signal, "SIGBREAK", None)
            if sigbreak is not None:
                handled.append(sigbreak)
            originals = {sig: signal.signal(sig, self.handle_exit) for sig in handled}
            try:
                yield
            finally:
                for sig, handler in originals.items():
                    signal.signal(sig, handler)

    uv_config = uvicorn.Config(
        "app.main:app",
        host=host,
        port=port,
        reload=False,
        workers=1,
        log_level="info",
        timeout_graceful_shutdown=10,
    )
    server = _LocalServer(uv_config)

    http_host = _format_http_host(_display_host(host))
    print(f"ChatApp binding: {host}:{port}", flush=True)
    print(f"Browser URL:     http://{http_host}:{port}/web/", flush=True)
    print(f"Health check:    http://{http_host}:{port}/api/v1/health", flush=True)
    if host in {"0.0.0.0", "::"}:
        print(
            "WARNING: CHATAPP_HOST explicitly exposes ChatApp on network interfaces. "
            "Use only with approved firewall/TLS controls; never expose publicly.",
            flush=True,
        )
    try:
        server.run()
    except KeyboardInterrupt:
        return 0
    except SystemExit as exc:
        code = exc.code if isinstance(exc.code, int) else 1
        if code == 0:
            return 0
        print(
            "ChatApp startup failed: the server could not bind or initialize; "
            "see the sanitized message above.",
            file=sys.stderr,
        )
        return code or 1
    except Exception as exc:
        print(
            f"ChatApp startup failed: {type(exc).__name__}; see the sanitized messages above. "
            "No secret values are printed.",
            file=sys.stderr,
        )
        return 1
    return 0


def main() -> int:
    try:
        config = _load_config()
        config.validate_runtime_config()
        host, port = config.HOST, config.PORT
    except Exception as exc:
        if type(exc).__name__ in {"ConfigError", "EnvConfigError"}:
            print(f"ChatApp startup blocked: {exc}", file=sys.stderr)
        else:
            print(
                "ChatApp startup blocked: configuration could not be loaded safely. "
                "Check .env and environment variables; no secret values are printed.",
                file=sys.stderr,
            )
        return 2

    lock = _SingleInstanceLock(port)
    try:
        try:
            locked = lock.acquire()
        except OSError:
            print(
                "ChatApp startup blocked: could not create the local single-instance lock.",
                file=sys.stderr,
            )
            return 1
        if not locked:
            print(
                f"ChatApp is already running on port {port}; refusing to start a duplicate process.",
                file=sys.stderr,
            )
            return 1
        try:
            try:
                _preflight_database()
            except Exception as exc:
                if type(exc).__name__ in {"MigrationError", "SchemaOutdatedError"}:
                    print(f"ChatApp startup blocked: {exc}", file=sys.stderr)
                else:
                    print(
                        "ChatApp startup blocked: database schema check failed; the database "
                        "was not migrated. Check the configured database path and run the "
                        "documented read-only dry run.",
                        file=sys.stderr,
                    )
                return 1

            from .log_redaction import install_log_redaction

            install_log_redaction()
            return _run_server(host, port)
        finally:
            lock.release()
    except KeyboardInterrupt:
        print("ChatApp stopped.", file=sys.stderr)
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
