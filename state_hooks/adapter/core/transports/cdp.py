"""
Chrome DevTools Protocol transport.

Long-lived WebSocket; sequential request/response; events with no `id` are dropped.
Concurrent calls are serialized by a lock so the daemon can multiplex adapters
safely without each adapter owning its own connection.
"""

from __future__ import annotations

import json
import os
import time
import urllib.request
from threading import Lock
from typing import Callable

for _k in ("http_proxy", "HTTP_PROXY", "https_proxy", "HTTPS_PROXY",
           "all_proxy", "ALL_PROXY"):
    os.environ.pop(_k, None)
os.environ["no_proxy"] = "127.0.0.1,localhost"
os.environ["NO_PROXY"] = "127.0.0.1,localhost"


class CDPError(RuntimeError):
    pass


class CDPClient:
    def __init__(self, port: int = 9222,
                 page_filter: Callable[[dict], bool] | None = None,
                 recv_timeout: float = 10.0):
        self.port = port
        self.page_filter = page_filter
        self.recv_timeout = recv_timeout
        self._ws = None
        self._msg_id = 0
        self._lock = Lock()

    def connect(self) -> "CDPClient":
        try:
            import websocket
        except ImportError as e:
            raise CDPError("websocket-client not installed: pip install websocket-client") from e

        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/json",
                                        timeout=5) as r:
                pages = json.loads(r.read())
        except Exception as e:
            raise CDPError(f"CDP HTTP fetch failed on port {self.port}: {e}") from e

        pages = [p for p in pages if p.get("type") == "page"]
        if self.page_filter:
            pages = [p for p in pages if self.page_filter(p)]
        if not pages:
            raise CDPError(f"No matching page on CDP port {self.port}")

        last_err = None
        for page in pages:
            url = page["webSocketDebuggerUrl"]
            ws = websocket.WebSocket()
            try:
                ws.connect(url, timeout=5)
                ws.settimeout(self.recv_timeout)
                ws.send(json.dumps({"id": 0, "method": "Runtime.evaluate",
                                    "params": {"expression": "1", "returnByValue": True}}))
                ws.recv()
                self._ws = ws
                self._msg_id = 0
                return self
            except Exception as e:
                last_err = e
                try:
                    ws.close()
                except Exception:
                    pass
        raise CDPError(f"All {len(pages)} CDP pages timed out: {last_err}")

    def is_alive(self) -> bool:
        if self._ws is None:
            return False
        try:
            return self._ws.connected
        except Exception:
            return False

    def evaluate(self, expression: str, *,
                 return_by_value: bool = True,
                 await_promise: bool = False,
                 user_gesture: bool = False,
                 timeout: float | None = None):
        if self._ws is None:
            raise CDPError("CDP not connected")
        timeout = timeout if timeout is not None else self.recv_timeout

        with self._lock:
            self._msg_id += 1
            mid = self._msg_id
            params = {
                "expression": expression,
                "returnByValue": return_by_value,
                "awaitPromise": await_promise,
            }
            if user_gesture:
                params["userGesture"] = True
            payload = {
                "id": mid,
                "method": "Runtime.evaluate",
                "params": params,
            }
            self._ws.send(json.dumps(payload))

            deadline = time.time() + timeout
            while time.time() < deadline:
                self._ws.settimeout(max(0.1, deadline - time.time()))
                try:
                    msg = json.loads(self._ws.recv())
                except Exception as e:
                    raise CDPError(f"CDP recv failed: {e}") from e

                if msg.get("id") != mid:
                    continue
                if "error" in msg:
                    raise CDPError(f"CDP error: {msg['error']}")
                result = msg.get("result", {}).get("result", {})
                if result.get("subtype") == "error":
                    raise CDPError(f"JS exception: {result.get('description', '')}")
                exc = msg.get("result", {}).get("exceptionDetails")
                if exc:
                    raise CDPError(f"JS exception: {exc.get('text', '')} "
                                   f"{exc.get('exception', {}).get('description', '')}")
                if return_by_value:
                    return result.get("value")
                return result

        raise CDPError("CDP evaluate timeout")

    def send_command(self, method: str, params: dict | None = None, *,
                     timeout: float | None = None):
        if self._ws is None:
            raise CDPError("CDP not connected")
        timeout = timeout if timeout is not None else self.recv_timeout

        with self._lock:
            self._msg_id += 1
            mid = self._msg_id
            payload: dict = {"id": mid, "method": method}
            if params:
                payload["params"] = params
            self._ws.send(json.dumps(payload))

            deadline = time.time() + timeout
            while time.time() < deadline:
                self._ws.settimeout(max(0.1, deadline - time.time()))
                try:
                    msg = json.loads(self._ws.recv())
                except Exception as e:
                    raise CDPError(f"CDP recv failed: {e}") from e
                if msg.get("id") != mid:
                    continue
                if "error" in msg:
                    raise CDPError(f"CDP error: {msg['error']}")
                return msg.get("result", {})

        raise CDPError("CDP send_command timeout")

    def close(self) -> None:
        if self._ws is not None:
            try:
                self._ws.close()
            except Exception:
                pass
            self._ws = None
