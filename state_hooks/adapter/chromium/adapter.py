"""
Chromium-family adapter (Chrome, Brave, Edge, Vivaldi).

All Chromium derivatives share the same Chrome DevTools Protocol surface
when launched with `--remote-debugging-port=N`. We reuse the existing CDP
transport and pull two distinct families of state:

  1. The list of open pages from CDP's HTTP `/json` endpoint — that gives
     us every tab's URL, title, type, and WebSocket debugger URL. No
     per-page connection needed.

  2. Per-target JS state from one cheap Runtime.evaluate on the *first*
     page: `navigator.userAgent`, `performance.now()`, etc. — these stand
     in for "what version is the browser, what URL is the active tab on"
     and avoid having to attach to N WebSockets when 90% of tasks only
     care about the foreground tab.

This adapter answers persistent + recently-volatile state. It does NOT
talk to the browser's profile-level SQLite (history, cookies, downloads
table) — those are locked while the browser is running. If a task truly
needs them, the right move is to launch Chromium with `--user-data-dir=`
pointing at a copy, then read that copy's `History`/`Cookies` sqlite.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import ClassVar

from ..core.adapters.base import Adapter, AdapterError
from ..core.schema import CanonicalState, Meta
from ..core.transports.cdp import CDPClient, CDPError


_TAB_JS = r"""
(function() {
  var errors = [];
  function _safe(name, f, def) { try { return f(); } catch(e) { errors.push(name + ': ' + e); return def; } }
  return {
    ok: true,
    location: {
      href:     location.href,
      origin:   location.origin,
      pathname: location.pathname,
      hash:     location.hash,
      search:   location.search,
    },
    title:    document.title,
    referrer: document.referrer,
    visibility_state: document.visibilityState,
    has_focus: document.hasFocus ? !!document.hasFocus() : null,
    scroll: { x: window.scrollX, y: window.scrollY },
    viewport: { w: window.innerWidth, h: window.innerHeight,
                dpr: window.devicePixelRatio },
    user_agent: navigator.userAgent,
    online: navigator.onLine,
    cookies_count: _safe('cookies_len',
                         function(){ return (document.cookie || '').split(';').filter(Boolean).length; },
                         0),
    errors: errors
  };
})()
"""


class ChromiumAdapter(Adapter):
    software: ClassVar[str] = "chromium"

    def __init__(self, port: int = 9222, *,
                 variant: str = "chromium",
                 page_url_substring: str | None = None):
        """
        Args:
          port:    CDP port the browser was launched with.
          variant: free-form label for `meta.software` namespace ("chrome",
                   "brave", "edge", ...). The adapter behaves identically
                   regardless.
          page_url_substring: when set, the foreground-tab probe attaches to
            the first page whose URL contains this substring rather than
            CDP's default ordering (which is "most-recent-active").
        """
        self.port = port
        self.variant = variant
        self.page_url_substring = page_url_substring
        self._cdp: CDPClient | None = None

    # ── lifecycle ─────────────────────────────────────────────────────────

    def connect(self) -> None:
        page_filter = None
        if self.page_url_substring:
            sub = self.page_url_substring
            page_filter = lambda p: sub in (p.get("url") or "")
        try:
            self._cdp = CDPClient(port=self.port, page_filter=page_filter).connect()
        except CDPError as e:
            raise AdapterError(str(e)) from e

    def is_alive(self) -> bool:
        return self._cdp is not None and self._cdp.is_alive()

    def close(self) -> None:
        if self._cdp is not None:
            self._cdp.close()
            self._cdp = None

    # ── snapshot ──────────────────────────────────────────────────────────

    def snapshot(self) -> CanonicalState:
        if self._cdp is None:
            raise AdapterError("not connected — call connect() first")

        tabs, list_error = self._list_tabs()

        try:
            active = self._cdp.evaluate(_TAB_JS, return_by_value=True)
        except CDPError as e:
            raise AdapterError(f"CDP evaluate failed: {e}") from e
        if not active or not active.get("ok"):
            raise AdapterError(f"chromium probe failed: {active}")

        meta = Meta(
            software=self.variant,
            app_version=self._parse_browser_version(active.get("user_agent")),
            window_title=active.get("title"),
            filename=None,
            modified=None,
        )
        state = {
            "browser": {
                "user_agent": active.get("user_agent"),
                "online":     active.get("online"),
                "tab_count":  len(tabs),
            },
            "tabs":   tabs,
            "active": {
                "url":              (active.get("location") or {}).get("href"),
                "origin":           (active.get("location") or {}).get("origin"),
                "pathname":         (active.get("location") or {}).get("pathname"),
                "title":            active.get("title"),
                "referrer":         active.get("referrer"),
                "has_focus":        active.get("has_focus"),
                "visibility_state": active.get("visibility_state"),
                "scroll":           active.get("scroll"),
                "viewport":         active.get("viewport"),
                "cookies_count":    active.get("cookies_count"),
            },
        }
        extra: dict = {"probe_errors": active.get("errors") or []}
        if list_error:
            extra["list_error"] = list_error
        return CanonicalState.new(self.variant, meta=meta, state=state,
                                  raw=None, extra=extra)

    # ── helpers ───────────────────────────────────────────────────────────

    def _list_tabs(self) -> tuple[list[dict], str | None]:
        url = f"http://127.0.0.1:{self.port}/json"
        try:
            with urllib.request.urlopen(url, timeout=2) as r:
                pages = json.loads(r.read())
        except (urllib.error.URLError, json.JSONDecodeError, OSError) as e:
            return [], f"tabs: {e}"
        tabs = []
        for p in pages:
            if p.get("type") != "page":
                continue
            tabs.append({
                "id":          p.get("id"),
                "url":         p.get("url"),
                "title":       p.get("title"),
                "type":        p.get("type"),
                "favicon_url": p.get("faviconUrl"),
                "attached":    bool(p.get("webSocketDebuggerUrl")),
            })
        return tabs, None

    @staticmethod
    def _parse_browser_version(ua: str | None) -> str | None:
        if not ua:
            return None
        # extract first token like "Chrome/120.0.0.0", "Brave/1.X", "Edg/120"
        for marker in ("Brave/", "Edg/", "Edge/", "OPR/", "Chrome/", "Chromium/"):
            i = ua.find(marker)
            if i >= 0:
                tail = ua[i + len(marker):]
                ver = tail.split(" ", 1)[0]
                return marker.rstrip("/") + " " + ver
        return None
