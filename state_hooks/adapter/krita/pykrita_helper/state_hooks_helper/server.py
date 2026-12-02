"""
TCP eval server that runs inside Krita's embedded CPython.

Wire protocol (line-delimited JSON):
  request:  {"id": <int>, "op": "eval"|"exec", "code": "<python>"}
  response: {"id": <int>, "ok": true,  "value": <jsonable>}
            {"id": <int>, "ok": false, "error": "<message>"}

All code execution runs on the Qt main thread by using a single-threaded
non-blocking TCP server polled via QTimer. This is necessary because Krita's
scripting API (openDocument, addView, node manipulation) is NOT thread-safe.

`_coerce()` flattens common PyKrita / Qt objects to JSON-friendly forms.
"""

from __future__ import annotations

import json
import select
import socket
import traceback

from PyQt5.QtCore import QTimer  # type: ignore


def _coerce(value, depth: int = 0):
    if depth > 4:
        return repr(value)
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, (list, tuple)):
        return [_coerce(v, depth + 1) for v in value]
    if isinstance(value, dict):
        return {str(k): _coerce(v, depth + 1) for k, v in value.items()}
    for attr in ("name", "fileName", "type", "value", "rgba"):
        if hasattr(value, attr) and callable(getattr(value, attr)):
            try:
                return _coerce(getattr(value, attr)(), depth + 1)
            except Exception:  # noqa: BLE001
                continue
    if hasattr(value, "width") and hasattr(value, "height") and \
       callable(value.width) and callable(value.height):
        try:
            return {"width": value.width(), "height": value.height()}
        except Exception:  # noqa: BLE001
            pass
    return repr(value)


def _safe(f, default=None):
    """Call f() and return its result; on any exception return default."""
    try:
        return f()
    except Exception:  # noqa: BLE001
        return default


def _make_env():
    """Build the eval/exec namespace."""
    try:
        import krita  # type: ignore
    except ImportError:
        krita = None
    env = {"krita": krita, "_coerce": _coerce, "_safe": _safe}
    if krita is not None:
        try:
            env["Krita"] = krita.Krita.instance()
        except Exception:  # noqa: BLE001
            pass
    return env


_ENV = None


def _handle(req: dict) -> dict:
    global _ENV
    if _ENV is None:
        _ENV = _make_env()
    rid = req.get("id")
    op = req.get("op")
    code = req.get("code", "")
    try:
        if op == "eval":
            value = eval(code, _ENV, {})
            return {"id": rid, "ok": True, "value": _coerce(value)}
        elif op == "exec":
            exec(code, _ENV)
            return {"id": rid, "ok": True}
        else:
            return {"id": rid, "ok": False, "error": f"unknown op: {op!r}"}
    except Exception:  # noqa: BLE001
        return {"id": rid, "ok": False, "error": traceback.format_exc(limit=4)}


class _MainThreadServer:
    """Non-blocking TCP server polled from the Qt main event loop via QTimer.

    Each poll iteration: accept new connections, read available data from
    existing connections, process complete requests, send responses. All of
    this runs on the main thread — no threading needed.
    """

    def __init__(self, host: str, port: int):
        self._srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._srv.bind((host, port))
        self._srv.listen(5)
        self._srv.setblocking(False)
        self._clients: dict[socket.socket, bytes] = {}  # sock → recv buffer
        self._timer = QTimer()
        self._timer.timeout.connect(self._poll)
        self._timer.start(5)  # poll every 5ms — responsive without starving UI

    def _poll(self):
        # Accept new connections
        try:
            while True:
                conn, _ = self._srv.accept()
                conn.setblocking(False)
                self._clients[conn] = b""
        except (BlockingIOError, OSError):
            pass

        if not self._clients:
            return

        # Check which clients have data ready
        readable = []
        try:
            readable, _, _ = select.select(list(self._clients.keys()), [], [], 0)
        except (ValueError, OSError):
            # Bad file descriptor — prune dead sockets
            dead = [s for s in self._clients if s.fileno() == -1]
            for s in dead:
                del self._clients[s]
            return

        for sock in readable:
            try:
                chunk = sock.recv(65536)
            except (ConnectionResetError, BrokenPipeError, OSError):
                sock.close()
                self._clients.pop(sock, None)
                continue
            if not chunk:
                # Client disconnected
                sock.close()
                self._clients.pop(sock, None)
                continue
            self._clients[sock] = self._clients.get(sock, b"") + chunk

        # Process complete lines (requests) from all clients
        to_remove = []
        for sock, buf in list(self._clients.items()):
            while b"\n" in buf:
                line, _, buf = buf.partition(b"\n")
                self._clients[sock] = buf
                line = line.strip()
                if not line:
                    continue
                try:
                    req = json.loads(line.decode("utf-8"))
                except Exception as e:  # noqa: BLE001
                    self._send(sock, {"id": None, "ok": False, "error": f"json: {e}"})
                    continue
                resp = _handle(req)
                if not self._send(sock, resp):
                    to_remove.append(sock)
                    break
        for sock in to_remove:
            sock.close()
            self._clients.pop(sock, None)

    def _send(self, sock: socket.socket, msg: dict) -> bool:
        try:
            data = (json.dumps(msg, default=str) + "\n").encode("utf-8")
            sock.sendall(data)
            return True
        except (ConnectionResetError, BrokenPipeError, OSError):
            return False

    def shutdown(self):
        self._timer.stop()
        for sock in list(self._clients.keys()):
            try:
                sock.close()
            except OSError:
                pass
        self._clients.clear()
        self._srv.close()


_server_instance: _MainThreadServer | None = None


def start(host: str = "127.0.0.1", port: int = 9335):
    """Start the main-thread polling server. Returns the server instance."""
    global _server_instance
    _server_instance = _MainThreadServer(host, port)
    print(f"[state_hooks_helper] listening on {host}:{port} (main-thread poll)", flush=True)
    return _server_instance
