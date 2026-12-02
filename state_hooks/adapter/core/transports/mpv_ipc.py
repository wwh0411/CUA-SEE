"""
mpv JSON IPC transport.

mpv exposes a Unix-socket protocol when launched with --input-ipc-server=PATH.
SMPlayer's MPVProcess (mpvprocess.cpp:101-105) auto-creates one at:

    {QStandardPaths::TempLocation}/smplayer-mpv-{pid_hex}

The protocol is line-delimited JSON: each request is one line, each response
also one line. Requests carry a `request_id`; responses echo it back. Events
arrive unsolicited with an `event` key and no `request_id`.

We do not subscribe to events — only request/response — so any incoming line
without a matching `request_id` is dropped.
"""

from __future__ import annotations

import glob
import json
import os
import socket
import tempfile
import time
from threading import Lock


class MpvIpcError(RuntimeError):
    pass


class MpvIpcClient:
    """Synchronous Unix-socket JSON client for mpv IPC."""

    def __init__(self, socket_path: str, recv_timeout: float = 5.0):
        self.socket_path = socket_path
        self.recv_timeout = recv_timeout
        self._sock: socket.socket | None = None
        self._buf = b""
        self._req_id = 0
        self._lock = Lock()

    # ── discovery ─────────────────────────────────────────────────────────

    @staticmethod
    def discover_smplayer_socket(pid: int | None = None) -> str | None:
        """Find the socket SMPlayer created for its mpv child.

        SMPlayer encodes its own PID in hex into the socket name. If `pid` is
        given, we look for that exact name; otherwise we return the most-recently
        modified `smplayer-mpv-*` socket in the standard temp location.
        """
        candidates = []
        for base in (tempfile.gettempdir(), "/tmp"):
            candidates.extend(glob.glob(os.path.join(base, "smplayer-mpv-*")))
        candidates = list(set(candidates))
        if pid is not None:
            wanted = f"smplayer-mpv-{pid:x}"
            for c in candidates:
                if os.path.basename(c) == wanted:
                    return c
            return None
        if not candidates:
            return None
        return max(candidates, key=os.path.getmtime)

    # ── lifecycle ─────────────────────────────────────────────────────────

    def connect(self) -> "MpvIpcClient":
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(self.recv_timeout)
        try:
            s.connect(self.socket_path)
        except (FileNotFoundError, ConnectionRefusedError) as e:
            raise MpvIpcError(f"cannot connect to mpv socket {self.socket_path}: {e}") from e
        self._sock = s
        return self

    def is_alive(self) -> bool:
        if self._sock is None:
            return False
        try:
            # Cheapest no-op: mpv accepts {"command":["get_version"]} on all builds.
            self.get_version()
            return True
        except Exception:
            return False

    def close(self) -> None:
        if self._sock is not None:
            try:
                self._sock.close()
            except Exception:
                pass
            self._sock = None
            self._buf = b""

    # ── protocol ──────────────────────────────────────────────────────────

    def _send(self, payload: dict) -> dict:
        if self._sock is None:
            raise MpvIpcError("not connected")
        with self._lock:
            self._req_id += 1
            rid = self._req_id
            payload = {**payload, "request_id": rid}
            line = (json.dumps(payload) + "\n").encode("utf-8")
            try:
                self._sock.sendall(line)
            except (BrokenPipeError, OSError) as e:
                raise MpvIpcError(f"send failed: {e}") from e

            deadline = time.time() + self.recv_timeout
            while time.time() < deadline:
                # read until next newline
                while b"\n" not in self._buf:
                    self._sock.settimeout(max(0.1, deadline - time.time()))
                    try:
                        chunk = self._sock.recv(4096)
                    except socket.timeout as e:
                        raise MpvIpcError(f"recv timeout waiting for request_id={rid}") from e
                    if not chunk:
                        raise MpvIpcError("mpv socket closed mid-request")
                    self._buf += chunk
                line, _, self._buf = self._buf.partition(b"\n")
                try:
                    msg = json.loads(line.decode("utf-8"))
                except json.JSONDecodeError:
                    continue
                if msg.get("request_id") == rid:
                    return msg
                # ignore events (have 'event' key, no 'request_id') and unrelated replies
            raise MpvIpcError(f"timed out waiting for request_id={rid}")

    # ── high-level helpers ────────────────────────────────────────────────

    def command(self, *args) -> dict:
        return self._send({"command": list(args)})

    def get_property(self, name: str, default=None):
        msg = self.command("get_property", name)
        if msg.get("error") == "success":
            return msg.get("data", default)
        return default

    def get_properties(self, names: list[str]) -> dict[str, object]:
        """Sequential fetch — mpv has no native batch op."""
        return {n: self.get_property(n) for n in names}

    def get_property_list(self) -> list[str]:
        return self.get_property("property-list", []) or []

    def set_property(self, name: str, value) -> dict:
        return self._send({"command": ["set_property", name, value]})

    def get_version(self) -> str:
        msg = self.command("get_version")
        if msg.get("error") == "success":
            return str(msg.get("data"))
        raise MpvIpcError(f"get_version failed: {msg}")
