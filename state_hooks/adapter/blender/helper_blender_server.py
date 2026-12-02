#!/usr/bin/env python3
"""
Run INSIDE Blender:

    blender --python state_hooks/blender/helper_blender_server.py

This script starts a small TCP server on 127.0.0.1:9333 that accepts
line-delimited JSON requests and runs them against the live `bpy` API.

Protocol (one request per line, one response per line):
  request:  {"id": <int>, "op": "eval"|"exec", "code": "<python>"}
  response: {"id": <int>, "ok": true,  "value": <jsonable>}
            {"id": <int>, "ok": false, "error": "<message>"}

`eval` returns the value of a single expression — common bpy types
(Vector, Color, Euler, IDProperty, Matrix) are coerced to list/dict before
JSON encoding. Non-JSON-serializable objects fall back to `repr()`.

`exec` runs a multi-statement block. It does not return a value.

Threading: the server runs in a background daemon thread so it does not
block Blender's main loop. Requests are processed sequentially per client.
All bpy access happens on whichever thread receives a request — Blender's
API is technically not thread-safe in the general case, but read-only
introspection (which is all this skill's adapters do) is fine in practice.

Configurable via env or CLI args after the Blender `--` separator:
  --port=NNN           default 9333
  --host=A.B.C.D       default 127.0.0.1
"""

from __future__ import annotations

import json
import socket
import socketserver
import sys
import threading
import time
import traceback

try:
    import bpy  # type: ignore
    import mathutils  # type: ignore
except ImportError:
    print("[helper_blender_server] ERROR: must run inside Blender (no bpy)")
    sys.exit(1)


HOST = "127.0.0.1"
PORT = 9333

_argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
for _a in _argv:
    if _a.startswith("--port="):
        PORT = int(_a.split("=", 1)[1])
    elif _a.startswith("--host="):
        HOST = _a.split("=", 1)[1]


# ── value coercion ────────────────────────────────────────────────────────────

def _coerce(value, depth: int = 0):
    """Convert bpy / mathutils / IDProperty values to JSON-friendly forms."""
    if depth > 4:
        return repr(value)
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, (mathutils.Vector, mathutils.Color, mathutils.Euler)):
        return list(value)
    if isinstance(value, mathutils.Quaternion):
        return [value.w, value.x, value.y, value.z]
    if isinstance(value, mathutils.Matrix):
        return [list(row) for row in value]
    if isinstance(value, (list, tuple)):
        return [_coerce(v, depth + 1) for v in value]
    if isinstance(value, dict):
        return {str(k): _coerce(v, depth + 1) for k, v in value.items()}
    # IDPropertyArray / IDPropertyGroup
    try:
        if hasattr(value, "to_list"):
            return _coerce(value.to_list(), depth + 1)
        if hasattr(value, "to_dict"):
            return _coerce(value.to_dict(), depth + 1)
    except Exception:  # noqa: BLE001
        pass
    return repr(value)


# ── handler ───────────────────────────────────────────────────────────────────

_ENV: dict = {"bpy": bpy, "mathutils": mathutils, "_coerce": _coerce}


def _handle(req: dict) -> dict:
    rid = req.get("id")
    op = req.get("op")
    code = req.get("code", "")
    try:
        if op == "eval":
            value = eval(code, _ENV, {})
            return {"id": rid, "ok": True, "value": _coerce(value)}
        elif op == "exec":
            exec(code, _ENV, {})
            return {"id": rid, "ok": True}
        else:
            return {"id": rid, "ok": False, "error": f"unknown op: {op!r}"}
    except Exception:  # noqa: BLE001
        return {"id": rid, "ok": False,
                "error": traceback.format_exc(limit=4)}


class _LineHandler(socketserver.StreamRequestHandler):
    def handle(self):
        try:
            for raw in self.rfile:
                raw = raw.strip()
                if not raw:
                    continue
                try:
                    req = json.loads(raw.decode("utf-8"))
                except Exception as e:  # noqa: BLE001
                    self._send({"id": None, "ok": False,
                                "error": f"json: {e}"})
                    continue
                self._send(_handle(req))
        except (ConnectionResetError, BrokenPipeError):
            return

    def _send(self, msg: dict):
        try:
            line = (json.dumps(msg, default=str) + "\n").encode("utf-8")
            self.wfile.write(line)
        except (ConnectionResetError, BrokenPipeError):
            pass


class _ThreadedServer(socketserver.ThreadingMixIn, socketserver.TCPServer):
    daemon_threads = True
    allow_reuse_address = True


def _serve():
    srv = _ThreadedServer((HOST, PORT), _LineHandler)
    print(f"[helper_blender_server] listening on {HOST}:{PORT}", flush=True)
    srv.serve_forever()


threading.Thread(target=_serve, daemon=True).start()

# Keep stdout flushed and yield to Blender's event loop
print(f"[helper_blender_server] ready (PID={socket.gethostname()}@{time.time():.0f})",
      flush=True)
