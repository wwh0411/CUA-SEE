"""
Brave browser state adapter.

Brave is a Chromium-based browser that exposes extra APIs on top of the
standard CDP surface. This adapter captures:

  1. Standard per-page/tab state (URL, title, scroll, focus, etc.) via CDP
     Runtime.evaluate — identical to the generic ChromiumAdapter, but probes
     additional Brave-specific globals.

  2. Brave-specific state collected from the new-tab WebUI page:
       - navigator.brave.isBrave()               — confirms identity
       - chrome.braveRewards.getRewardsEnabled()  — Rewards on/off
       - chrome.braveRewards.isSupported()        — Rewards available
       - chrome.braveRewards.isInitialized()      — wallet initialised
       - chrome.bookmarks.getTree()               — bookmark tree summary
       - chrome.topSites.get()                    — pinned new-tab sites

  3. Browser-level metadata from the /json/version CDP HTTP endpoint:
       - Chrome/Brave version string
       - WebKit version
       - User-Agent (includes "Brave" brand in userAgentData)

  4. Tab list from /json HTTP endpoint:
       - Each open page: id, url, title, favicon_url, attached

Architecture notes
------------------
* The Brave Rewards, bookmarks, and topSites APIs are only exposed on
  privileged WebUI pages (chrome://newtab/, chrome://rewards-panel*, etc.).
  Regular https:// pages do NOT have these APIs.  The adapter therefore
  always attaches to the first *page* target (which is usually the active
  tab).  If the active tab is a regular https:// page these API calls fail
  silently and are reported as None (not an error).

* Shields per-tab state (ad/tracker block counts) is not exposed via any
  stable JS API accessible from page context or via CDP.  The raw counts
  live in the browser process and are only available through the internal
  mojo IPC that Brave's own panel extension uses.  This is documented as a
  known gap in state_catalog.md.

* The adapter is safe to run while Brave is open on any page; it will always
  return a valid snapshot, even if Brave-specific fields are null.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import ClassVar

from ..core.adapters.base import Adapter, AdapterError
from ..core.schema import CanonicalState, Meta
from ..core.transports.cdp import CDPClient, CDPError


# ---------------------------------------------------------------------------
# JavaScript injected into the attached tab (runs in page context).
# The new-tab page exposes chrome.braveRewards / chrome.bookmarks / etc.;
# regular pages expose only the basic window.* APIs.  All calls are guarded
# so failures on non-privileged pages produce null rather than exceptions.
# ---------------------------------------------------------------------------

_BRAVE_JS = r"""
(async function() {
  var r = {};
  var errors = [];

  function safe(name, fn, def_) {
    try { return fn(); } catch(e) { errors.push(name + ': ' + e); return def_; }
  }
  async function safeAsync(name, fn, def_) {
    try { return await fn(); } catch(e) { errors.push(name + ': ' + e); return def_; }
  }

  // ── standard page state ──────────────────────────────────────────────────
  r.location = {
    href:     location.href,
    origin:   location.origin,
    pathname: location.pathname,
    hash:     location.hash,
    search:   location.search,
  };
  r.title      = document.title;
  r.referrer   = document.referrer;
  r.visibility_state = document.visibilityState;
  r.has_focus  = document.hasFocus ? !!document.hasFocus() : null;
  r.scroll     = { x: window.scrollX, y: window.scrollY };
  r.viewport   = { w: window.innerWidth, h: window.innerHeight,
                   dpr: window.devicePixelRatio };
  r.user_agent = navigator.userAgent;
  r.online     = navigator.onLine;
  r.history_length = safe('history.length', () => history.length, null);
  r.cookies_count  = safe('cookies',
    () => (document.cookie || '').split(';').filter(Boolean).length, 0);

  // ── Brave identity ───────────────────────────────────────────────────────
  // navigator.brave.isBrave() is a Promise (resolves to true in Brave only)
  r.is_brave = false;
  if (navigator.brave && navigator.brave.isBrave) {
    r.is_brave = await safeAsync('isBrave', () => navigator.brave.isBrave(), false);
  }

  // UserAgentData brands — Brave shows brand "Brave" here
  r.ua_brands = null;
  r.ua_platform = null;
  if (navigator.userAgentData) {
    r.ua_brands   = safe('ua_brands',   () => navigator.userAgentData.brands,   null);
    r.ua_platform = safe('ua_platform', () => navigator.userAgentData.platform, null);
  }

  // ── Brave Rewards (only available on chrome://newtab/ and rewards pages) ─
  r.rewards = { enabled: null, supported: null, initialized: null };
  if (typeof chrome !== 'undefined' && chrome.braveRewards) {
    r.rewards.enabled = await safeAsync('rewards.enabled',
      () => new Promise(res => chrome.braveRewards.getRewardsEnabled(res)), null);
    r.rewards.supported = await safeAsync('rewards.supported',
      () => new Promise(res => chrome.braveRewards.isSupported(res)), null);
    r.rewards.initialized = await safeAsync('rewards.initialized',
      () => new Promise(res => chrome.braveRewards.isInitialized(res)), null);
  }

  // ── Bookmarks (available on new-tab and chrome:// pages) ─────────────────
  r.bookmark_count = null;
  if (typeof chrome !== 'undefined' && chrome.bookmarks) {
    r.bookmark_count = await safeAsync('bookmarks', async () => {
      var tree = await new Promise(res => chrome.bookmarks.getTree(res));
      function count(nodes) {
        if (!nodes) return 0;
        var c = 0;
        for (var n of nodes) {
          if (n.url) c++;
          c += count(n.children);
        }
        return c;
      }
      return count(tree);
    }, null);
  }

  // ── Top sites (pinned new-tab favourites) ─────────────────────────────────
  r.top_sites = null;
  if (typeof chrome !== 'undefined' && chrome.topSites) {
    r.top_sites = await safeAsync('topSites',
      () => new Promise(res => chrome.topSites.get(res)), null);
  }

  r.errors = errors;
  return r;
})()
"""


class BraveAdapter(Adapter):
    """State adapter for the Brave browser (Chromium-based, CDP port 9228).

    Args:
        port: CDP remote-debugging port Brave was launched with (default 9228).
        page_url_substring: when set, attach to the first page whose URL
            contains this string rather than the default (first page target).
    """

    software: ClassVar[str] = "brave"

    def __init__(self, port: int = 9228, *,
                 page_url_substring: str | None = None):
        self.port = port
        self.page_url_substring = page_url_substring
        self._cdp: CDPClient | None = None

    # ── lifecycle ─────────────────────────────────────────────────────────────

    def connect(self) -> None:
        page_filter = None
        if self.page_url_substring:
            sub = self.page_url_substring
            page_filter = lambda p: sub in (p.get("url") or "")
        try:
            self._cdp = CDPClient(
                port=self.port, page_filter=page_filter
            ).connect()
        except CDPError as e:
            raise AdapterError(str(e)) from e

    def is_alive(self) -> bool:
        return self._cdp is not None and self._cdp.is_alive()

    def close(self) -> None:
        if self._cdp is not None:
            self._cdp.close()
            self._cdp = None

    # ── snapshot ──────────────────────────────────────────────────────────────

    def snapshot(self) -> CanonicalState:
        if self._cdp is None:
            raise AdapterError("not connected — call connect() first")

        # 1. List all open tabs
        tabs, list_error = self._list_tabs()

        # 2. Browser version from CDP HTTP endpoint
        browser_version = self._fetch_browser_version()

        # 3. Per-page JS probe (async, uses awaitPromise)
        try:
            page = self._cdp.evaluate(
                _BRAVE_JS,
                return_by_value=True,
                await_promise=True,
                timeout=15.0,
            )
        except CDPError as e:
            raise AdapterError(f"CDP evaluate failed: {e}") from e

        if not page or not isinstance(page, dict):
            raise AdapterError(f"Brave JS probe returned unexpected value: {page!r}")

        # 4. Determine Brave version from UA brands or browser version info
        version_str = self._parse_brave_version(
            page.get("user_agent"),
            page.get("ua_brands"),
            browser_version,
        )

        meta = Meta(
            software="brave",
            app_version=version_str,
            window_title=page.get("title"),
            filename=None,
            modified=None,
        )

        loc = page.get("location") or {}
        rewards = page.get("rewards") or {}

        state = {
            "browser": {
                "user_agent": page.get("user_agent"),
                "online":     page.get("online"),
                "tab_count":  len(tabs),
                "cdp_version": browser_version,
            },
            "tabs": tabs,
            "active": {
                "url":              loc.get("href"),
                "origin":           loc.get("origin"),
                "pathname":         loc.get("pathname"),
                "title":            page.get("title"),
                "referrer":         page.get("referrer"),
                "has_focus":        page.get("has_focus"),
                "visibility_state": page.get("visibility_state"),
                "scroll":           page.get("scroll"),
                "viewport":         page.get("viewport"),
                "history_length":   page.get("history_length"),
                "cookies_count":    page.get("cookies_count"),
            },
            "brave": {
                "is_brave":      page.get("is_brave"),
                "ua_brands":     page.get("ua_brands"),
                "ua_platform":   page.get("ua_platform"),
                "rewards": {
                    "enabled":     rewards.get("enabled"),
                    "supported":   rewards.get("supported"),
                    "initialized": rewards.get("initialized"),
                },
                "bookmark_count": page.get("bookmark_count"),
                "top_sites":      page.get("top_sites"),
            },
        }

        extra: dict = {
            "probe_errors": page.get("errors") or [],
            "port": self.port,
        }
        if list_error:
            extra["list_error"] = list_error

        return CanonicalState.new(
            "brave",
            meta=meta,
            state=state,
            raw=None,
            extra=extra,
        )

    # ── helpers ───────────────────────────────────────────────────────────────

    def _list_tabs(self) -> tuple[list[dict], str | None]:
        url = f"http://127.0.0.1:{self.port}/json"
        try:
            with urllib.request.urlopen(url, timeout=3) as r:
                pages = json.loads(r.read())
        except (urllib.error.URLError, json.JSONDecodeError, OSError) as e:
            return [], f"tab list: {e}"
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

    def _fetch_browser_version(self) -> dict | None:
        url = f"http://127.0.0.1:{self.port}/json/version"
        try:
            with urllib.request.urlopen(url, timeout=3) as r:
                return json.loads(r.read())
        except Exception:
            return None

    @staticmethod
    def _parse_brave_version(
        ua: str | None,
        ua_brands: list | None,
        cdp_version: dict | None,
    ) -> str | None:
        """Extract a human-readable Brave version string.

        Preference order:
          1. "Brave/<version>" from userAgentData.brands
          2. CDP /json/version "Browser" field ("Chrome/X.Y.Z")
          3. Parse user-agent string
        """
        # 1. ua_brands contains {"brand": "Brave", "version": "147"}
        if ua_brands:
            for brand in ua_brands:
                if isinstance(brand, dict) and brand.get("brand") == "Brave":
                    return f"Brave/{brand.get('version', '?')}"

        # 2. CDP version endpoint
        if cdp_version and cdp_version.get("Browser"):
            return cdp_version["Browser"]  # e.g. "Chrome/147.0.7727.137"

        # 3. Fallback: scan user-agent
        if ua:
            for marker in ("Brave/", "Chrome/", "Chromium/"):
                i = ua.find(marker)
                if i >= 0:
                    tail = ua[i + len(marker):]
                    ver = tail.split(" ", 1)[0]
                    return marker.rstrip("/") + " " + ver

        return None
