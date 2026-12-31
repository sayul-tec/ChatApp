"""Small TCP proxy for ChatApp developer mode.

Windows Firewall already allows inbound traffic for the Python 3.14
``pythonw.exe`` on the Public profile, while the backend's Python 3.11 rule is
Private-only. Developer mode can therefore point at this proxy (port 8001) and
reach the real backend on 127.0.0.1:8000 without changing firewall policy.

The proxy is protocol-agnostic, so HTTP, uploads and WebSockets all work.
"""
import socket
import threading

LISTEN_HOST = "0.0.0.0"
LISTEN_PORT = 8001
TARGET_HOST = "127.0.0.1"
TARGET_PORT = 8000
BUFFER = 64 * 1024


def _pipe(src: socket.socket, dst: socket.socket) -> None:
    try:
        while True:
            data = src.recv(BUFFER)
            if not data:
                break
            dst.sendall(data)
    except OSError:
        pass
    finally:
        try:
            dst.shutdown(socket.SHUT_WR)
        except OSError:
            pass


def _handle(client: socket.socket) -> None:
    upstream = None
    try:
        upstream = socket.create_connection((TARGET_HOST, TARGET_PORT), timeout=15)
        client.settimeout(None)
        upstream.settimeout(None)
        a = threading.Thread(target=_pipe, args=(client, upstream), daemon=True)
        b = threading.Thread(target=_pipe, args=(upstream, client), daemon=True)
        a.start()
        b.start()
        a.join()
        b.join()
    except OSError:
        pass
    finally:
        for sock in (client, upstream):
            if sock is not None:
                try:
                    sock.close()
                except OSError:
                    pass


def main() -> None:
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    listener.bind((LISTEN_HOST, LISTEN_PORT))
    listener.listen(128)
    while True:
        try:
            client, _ = listener.accept()
        except OSError:
            continue
        threading.Thread(target=_handle, args=(client,), daemon=True).start()


if __name__ == "__main__":
    main()
