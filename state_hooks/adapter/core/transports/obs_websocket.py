"""
obs-websocket v5 transport.

OBS Studio ships an `obs-websocket` plugin that listens on TCP port 4455 by
default. The protocol is JSON-over-WebSocket with these op codes:

  0  Hello                — server → client on connect
  1  Identify             — client → server
  2  Identified           — server → client
  6  Request              — client → server
  7  RequestResponse      — server → client
  5  Event                — server → client (we drop these)

If the server has a password configured, `Hello` carries an
`authentication` block (`challenge`, `salt`). The client must reply in
`Identify` with `authentication = Base64(SHA256(Base64(SHA256(password +
salt)) + challenge))`.

This transport handles that handshake and exposes a simple `request(type,
data?)` synchronous call. Events are silently dropped to match the rest
of state_hooks's snapshot-only pattern.
"""

from __future__ import annotations

import base64
import hashlib
import json
import time
import uuid
from threading import Lock


class ObsWsError(RuntimeError):
    pass


class ObsWsClient:
    OP_HELLO       = 0
    OP_IDENTIFY    = 1
    OP_IDENTIFIED  = 2
    OP_EVENT       = 5
    OP_REQUEST     = 6
    OP_RESPONSE    = 7

    def __init__(self, host: str = "127.0.0.1", port: int = 4455,
                 password: str | None = None, recv_timeout: float = 5.0,
                 *, event_subscriptions: int = 0):
        self.host = host
        self.port = port
        self.password = password
        self.recv_timeout = recv_timeout
        self.event_subscriptions = event_subscriptions
        self._ws = None
        self._lock = Lock()
        self._server_version: str | None = None
        self._negotiated_rpc_version: int | None = None

    # ── lifecycle ─────────────────────────────────────────────────────────

    def connect(self) -> "ObsWsClient":
        try:
            import websocket
        except ImportError as e:
            raise ObsWsError(
                "websocket-client not installed: pip install websocket-client") from e

        url = f"ws://{self.host}:{self.port}"
        ws = websocket.WebSocket()
        try:
            ws.connect(url, timeout=self.recv_timeout)
            ws.settimeout(self.recv_timeout)
        except Exception as e:  # noqa: BLE001
            raise ObsWsError(f"connect to {url} failed: {e}") from e
        self._ws = ws

        # Wait for Hello, then send Identify.
        hello = self._recv_op(self.OP_HELLO)
        data = hello.get("d", {})
        self._server_version = data.get("obsWebSocketVersion")
        auth_block = data.get("authentication")
        rpc_version = data.get("rpcVersion", 1)

        identify_payload: dict = {
            "rpcVersion": rpc_version,
            "eventSubscriptions": self.event_subscriptions,
        }
        if auth_block:
            if not self.password:
                raise ObsWsError(
                    "OBS requires authentication but no password was provided")
            identify_payload["authentication"] = self._build_auth(
                self.password, auth_block.get("salt", ""),
                auth_block.get("challenge", ""))
        self._send({"op": self.OP_IDENTIFY, "d": identify_payload})

        identified = self._recv_op(self.OP_IDENTIFIED)
        self._negotiated_rpc_version = identified.get("d", {}).get("negotiatedRpcVersion")
        return self

    def is_alive(self) -> bool:
        if self._ws is None:
            return False
        try:
            return self._ws.connected
        except Exception:  # noqa: BLE001
            return False

    def close(self) -> None:
        if self._ws is not None:
            try:
                self._ws.close()
            except Exception:  # noqa: BLE001
                pass
            self._ws = None

    @property
    def server_version(self) -> str | None:
        return self._server_version

    # ── protocol ──────────────────────────────────────────────────────────

    def _send(self, msg: dict) -> None:
        if self._ws is None:
            raise ObsWsError("not connected")
        self._ws.send(json.dumps(msg))

    def _recv(self) -> dict:
        if self._ws is None:
            raise ObsWsError("not connected")
        try:
            raw = self._ws.recv()
        except Exception as e:  # noqa: BLE001
            raise ObsWsError(f"recv failed: {e}") from e
        if not raw:
            raise ObsWsError("socket closed")
        try:
            return json.loads(raw)
        except json.JSONDecodeError as e:
            raise ObsWsError(f"non-JSON frame: {e}") from e

    def _recv_op(self, expected_op: int) -> dict:
        deadline = time.time() + self.recv_timeout
        while time.time() < deadline:
            msg = self._recv()
            op = msg.get("op")
            if op == expected_op:
                return msg
            if op == self.OP_EVENT:
                continue  # drop unsolicited events
            # other ops in handshake context: surface error
            raise ObsWsError(f"unexpected op={op} during handshake: {msg}")
        raise ObsWsError(f"timed out waiting for op={expected_op}")

    @staticmethod
    def _build_auth(password: str, salt: str, challenge: str) -> str:
        h1 = hashlib.sha256((password + salt).encode("utf-8")).digest()
        secret = base64.b64encode(h1).decode("ascii")
        h2 = hashlib.sha256((secret + challenge).encode("utf-8")).digest()
        return base64.b64encode(h2).decode("ascii")

    def request(self, request_type: str, data: dict | None = None,
                *, timeout: float | None = None) -> dict:
        """Send a Request and wait for its matching RequestResponse."""
        if self._ws is None:
            raise ObsWsError("not connected")
        request_id = str(uuid.uuid4())
        msg = {
            "op": self.OP_REQUEST,
            "d": {
                "requestType": request_type,
                "requestId":   request_id,
                "requestData": data or {},
            },
        }
        timeout = timeout if timeout is not None else self.recv_timeout
        with self._lock:
            self._send(msg)
            deadline = time.time() + timeout
            while time.time() < deadline:
                self._ws.settimeout(max(0.1, deadline - time.time()))
                resp = self._recv()
                if resp.get("op") != self.OP_RESPONSE:
                    continue
                d = resp.get("d") or {}
                if d.get("requestId") != request_id:
                    continue
                status = d.get("requestStatus") or {}
                if not status.get("result"):
                    raise ObsWsError(
                        f"OBS request {request_type} failed: "
                        f"code={status.get('code')} comment={status.get('comment')}")
                return d.get("responseData") or {}
            raise ObsWsError(f"OBS request {request_type} timeout (id={request_id})")
