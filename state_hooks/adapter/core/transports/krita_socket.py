"""
TCP transport for Krita's PyKrita (CPython) interpreter.

Like Blender, Krita embeds CPython and exposes a scripting API but does
not run any external IPC by itself. We bring up that surface ourselves
with a small PyKrita extension (`state_hooks/krita/pykrita_helper/...`)
that opens a TCP server on `127.0.0.1:9335` and `eval`s the Python
expressions we send.

The wire format is the same line-delimited-JSON protocol as
`bpy_socket.py` — kept as a separate module so the two surfaces can evolve
independently (Krita's coercion rules differ — `QImage`, `Node`, `Resource`
etc. — and live in the helper extension, not here).

Protocol:
  request:  {"id": <int>, "op": "eval"|"exec", "code": "<python>"}
  response: {"id": <int>, "ok": true,  "value": <jsonable>}
            {"id": <int>, "ok": false, "error": "<message>"}
"""

from __future__ import annotations

import json
import socket
import time
from threading import Lock


class KritaSocketError(RuntimeError):
    pass


class KritaSocketClient:
    def __init__(self, host: str = "127.0.0.1", port: int = 9335,
                 recv_timeout: float = 10.0):
        self.host = host
        self.port = port
        self.recv_timeout = recv_timeout
        self._sock: socket.socket | None = None
        self._buf = b""
        self._req_id = 0
        self._lock = Lock()

    def connect(self) -> "KritaSocketClient":
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.settimeout(self.recv_timeout)
        try:
            s.connect((self.host, self.port))
        except (ConnectionRefusedError, OSError) as e:
            raise KritaSocketError(
                f"cannot connect to Krita helper at {self.host}:{self.port}: {e}. "
                f"Install state_hooks/krita/pykrita_helper into Krita's "
                f"pykrita directory and enable it under Settings → Configure "
                f"Krita → Python Plugin Manager."
            ) from e
        self._sock = s
        return self

    def is_alive(self) -> bool:
        if self._sock is None:
            return False
        try:
            return bool(self.eval("True"))
        except Exception:  # noqa: BLE001
            return False

    def close(self) -> None:
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None
            self._buf = b""

    # ── protocol ──────────────────────────────────────────────────────────

    def _send(self, payload: dict) -> dict:
        if self._sock is None:
            raise KritaSocketError("not connected")
        with self._lock:
            self._req_id += 1
            rid = self._req_id
            payload = {**payload, "id": rid}
            line = (json.dumps(payload) + "\n").encode("utf-8")
            try:
                self._sock.sendall(line)
            except (BrokenPipeError, OSError) as e:
                raise KritaSocketError(f"send failed: {e}") from e

            deadline = time.time() + self.recv_timeout
            while time.time() < deadline:
                while b"\n" not in self._buf:
                    self._sock.settimeout(max(0.1, deadline - time.time()))
                    try:
                        chunk = self._sock.recv(65536)
                    except socket.timeout as e:
                        raise KritaSocketError(f"recv timeout id={rid}") from e
                    if not chunk:
                        raise KritaSocketError("socket closed mid-request")
                    self._buf += chunk
                line, _, self._buf = self._buf.partition(b"\n")
                try:
                    msg = json.loads(line.decode("utf-8"))
                except json.JSONDecodeError:
                    continue
                if msg.get("id") != rid:
                    continue
                return msg
            raise KritaSocketError(f"timed out waiting for id={rid}")

    def eval(self, code: str):
        msg = self._send({"op": "eval", "code": code})
        if not msg.get("ok"):
            raise KritaSocketError(f"eval failed: {msg.get('error')}")
        return msg.get("value")

    def exec_(self, code: str) -> None:
        msg = self._send({"op": "exec", "code": code})
        if not msg.get("ok"):
            raise KritaSocketError(f"exec failed: {msg.get('error')}")
