"""
Generic HTTP+JSON transport.

Adapters whose target software exposes a REST API (Jupyter Server,
ComfyUI, OBS WebRocket-over-HTTP, etc.) share this transport so they don't
each re-implement bearer-token handling, JSON decoding, and URL stitching.

Sync, no global state, one Lock to serialize sequential requests sharing a
connection. We deliberately do *not* use requests/httpx to avoid pulling in
a dependency — Python's stdlib `urllib.request` is enough for what
adapters need.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request
from threading import Lock

# Strip proxy vars for localhost (same reason as cdp.py — corporate proxies
# happily steal 127.0.0.1 traffic and produce confusing HTML error bodies).
for _k in ("http_proxy", "HTTP_PROXY", "https_proxy", "HTTPS_PROXY",
           "all_proxy", "ALL_PROXY"):
    os.environ.pop(_k, None)
os.environ["no_proxy"] = "127.0.0.1,localhost"
os.environ["NO_PROXY"] = "127.0.0.1,localhost"


class HttpJsonError(RuntimeError):
    def __init__(self, message: str, *, status: int | None = None, body: str = ""):
        super().__init__(message)
        self.status = status
        self.body = body


class HttpJsonClient:
    def __init__(self, base_url: str, *,
                 token: str | None = None,
                 token_header: str = "Authorization",
                 token_scheme: str = "token",
                 recv_timeout: float = 5.0,
                 extra_headers: dict[str, str] | None = None):
        self.base_url = base_url.rstrip("/")
        self.token = token
        self.token_header = token_header
        self.token_scheme = token_scheme
        self.recv_timeout = recv_timeout
        self.extra_headers = dict(extra_headers or {})
        self._opener: urllib.request.OpenerDirector | None = None
        self._lock = Lock()

    # ── lifecycle ─────────────────────────────────────────────────────────

    def connect(self) -> "HttpJsonClient":
        proxy_handler = urllib.request.ProxyHandler({})
        self._opener = urllib.request.build_opener(proxy_handler)
        return self

    def is_alive(self) -> bool:
        return self._opener is not None

    def close(self) -> None:
        self._opener = None

    # ── core request ──────────────────────────────────────────────────────

    def _headers(self, *, body_type: str | None = None) -> dict[str, str]:
        h = dict(self.extra_headers)
        if self.token:
            if self.token_scheme:
                h[self.token_header] = f"{self.token_scheme} {self.token}"
            else:
                h[self.token_header] = self.token
        h.setdefault("Accept", "application/json")
        if body_type:
            h["Content-Type"] = body_type
        return h

    def request(self, method: str, path: str, *,
                params: dict | None = None,
                body: dict | None = None,
                expect_json: bool = True,
                timeout: float | None = None):
        if self._opener is None:
            raise HttpJsonError("HTTP client not connected")
        url = path if "://" in path else self.base_url + (
            path if path.startswith("/") else "/" + path)
        if params:
            sep = "&" if "?" in url else "?"
            url = url + sep + urllib.parse.urlencode(params)

        data_bytes = None
        if body is not None:
            data_bytes = json.dumps(body).encode("utf-8")
        req = urllib.request.Request(
            url, data=data_bytes, method=method,
            headers=self._headers(body_type="application/json" if body is not None else None),
        )
        timeout = timeout if timeout is not None else self.recv_timeout
        with self._lock:
            try:
                resp = self._opener.open(req, timeout=timeout)
            except urllib.error.HTTPError as e:
                raw = e.read().decode("utf-8", errors="replace")
                raise HttpJsonError(
                    f"HTTP {e.code} for {method} {url}: {raw[:200]}",
                    status=e.code, body=raw) from e
            except urllib.error.URLError as e:
                raise HttpJsonError(f"{method} {url} failed: {e.reason}") from e
            raw_bytes = resp.read()
        if not expect_json:
            return raw_bytes
        if not raw_bytes:
            return None
        try:
            return json.loads(raw_bytes.decode("utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError) as e:
            raise HttpJsonError(f"non-JSON response from {url}: {e}") from e

    # ── shorthand ─────────────────────────────────────────────────────────

    def get(self, path: str, **kw):
        return self.request("GET", path, **kw)

    def post(self, path: str, body: dict | None = None, **kw):
        return self.request("POST", path, body=body, **kw)
