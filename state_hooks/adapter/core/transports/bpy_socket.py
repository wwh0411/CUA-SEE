"""
TCP transport for Blender's embedded CPython (bpy).

Blender does not expose a debug protocol or an IPC socket out of the box, but
it ships a full Python interpreter. We bring up that surface by launching
Blender with a startup script (`blender/helper_blender_server.py`) that
listens on a TCP port and `exec`s the Python expressions we send.

Protocol:
  - line-delimited JSON over TCP
  - each request:   {"op": "eval"|"exec", "code": "<python>", "id": <int>}
  - each response:  {"id": <int>, "ok": bool, "value": <json> | "error": "..."}

`eval` returns the value of a single expression as JSON (the helper handles
common bpy types — Vector, Color, IDProperty, etc. — by coercing to dict
/list/scalar). `exec` runs a multi-statement block for setup; it does not
return a value beyond `{ok: true}`.

This transport intentionally does no Python-side parsing of the value — the
adapter decides shape. Keeping the wire format generic also lets future
adapters (FreeCAD, QGIS, anything embedding Python) reuse it.
"""

from __future__ import annotations

import json
import socket
import time
from threading import Lock


class BpySocketError(RuntimeError):
    pass


class BpySocketClient:
    def __init__(self, host: str = "127.0.0.1", port: int = 9333,
                 recv_timeout: float = 10.0):
        self.host = host
        self.port = port
        self.recv_timeout = recv_timeout
        self._sock: socket.socket | None = None
        self._buf = b""
        self._req_id = 0
        self._lock = Lock()

    # ── lifecycle ─────────────────────────────────────────────────────────

    def connect(self) -> "BpySocketClient":
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.settimeout(self.recv_timeout)
        try:
            s.connect((self.host, self.port))
        except (ConnectionRefusedError, OSError) as e:
            raise BpySocketError(
                f"cannot connect to Blender bpy socket at "
                f"{self.host}:{self.port}: {e}. Did you launch Blender with "
                f"--python state_hooks/blender/helper_blender_server.py ?"
            ) from e
        self._sock = s
        return self

    def is_alive(self) -> bool:
        if self._sock is None:
            return False
        try:
            return bool(self.eval("True"))
        except Exception:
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
            raise BpySocketError("not connected")
        with self._lock:
            self._req_id += 1
            rid = self._req_id
            payload = {**payload, "id": rid}
            line = (json.dumps(payload) + "\n").encode("utf-8")
            try:
                self._sock.sendall(line)
            except (BrokenPipeError, OSError) as e:
                raise BpySocketError(f"send failed: {e}") from e

            deadline = time.time() + self.recv_timeout
            while time.time() < deadline:
                while b"\n" not in self._buf:
                    self._sock.settimeout(max(0.1, deadline - time.time()))
                    try:
                        chunk = self._sock.recv(65536)
                    except socket.timeout as e:
                        raise BpySocketError(
                            f"recv timeout waiting for id={rid}") from e
                    if not chunk:
                        raise BpySocketError("bpy socket closed mid-request")
                    self._buf += chunk
                line, _, self._buf = self._buf.partition(b"\n")
                try:
                    msg = json.loads(line.decode("utf-8"))
                except json.JSONDecodeError:
                    continue
                if msg.get("id") != rid:
                    continue
                return msg
            raise BpySocketError(f"timed out waiting for id={rid}")

    # ── high level ────────────────────────────────────────────────────────

    def eval(self, code: str):
        msg = self._send({"op": "eval", "code": code})
        if not msg.get("ok"):
            raise BpySocketError(f"eval failed: {msg.get('error')}")
        return msg.get("value")

    def exec_(self, code: str) -> None:
        msg = self._send({"op": "exec", "code": code})
        if not msg.get("ok"):
            raise BpySocketError(f"exec failed: {msg.get('error')}")
