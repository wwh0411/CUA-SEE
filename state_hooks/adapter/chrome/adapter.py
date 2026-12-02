"""
Chrome browser state adapter.

Chrome is THE reference Chromium browser. This adapter captures:

  1. Standard per-page/tab state (URL, title, scroll, focus, etc.) via CDP
     Runtime.evaluate on the attached foreground tab.

  2. Chrome-specific state collected from privileged WebUI pages:
       - chrome.bookmarks.getTree()           — bookmark tree summary
       - chrome.topSites.get()                — top sites / most visited
       - chrome.management.getAll()           — installed extensions list

  3. Browser-level metadata from the /json/version CDP HTTP endpoint:
       - Chrome version string, V8 version, WebKit version, User-Agent

  4. Tab list from /json HTTP endpoint:
       - Each open page: id, url, title, favicon_url, attached

Architecture notes
------------------
* chrome.bookmarks, chrome.topSites, and chrome.management are only
  exposed on privileged WebUI pages (chrome://newtab/, chrome://extensions,
  etc.).  Regular https:// pages do NOT have these APIs.  The adapter
  attaches to the first *page* target (usually the active tab); if the
  active tab is a regular page these API calls fail silently and are
  reported as None.

* The adapter is safe to run while Chrome is open on any page; it will
  always return a valid snapshot even if Chrome-specific fields are null.
"""

from __future__ import annotations

import json
import os
import platform
import sqlite3
import urllib.error
import urllib.request
from typing import ClassVar
from urllib.parse import urlparse

from ..core.adapters.base import Adapter, AdapterError
from ..core.schema import CanonicalState, Meta
from ..core.transports.cdp import CDPClient, CDPError


_CHROME_JS = r"""
(async function() {
  var r = {};
  var errors = [];

  function safe(name, fn, def_) {
    try { return fn(); } catch(e) { errors.push(name + ': ' + e); return def_; }
  }
  async function safeAsync(name, fn, def_) {
    try { return await fn(); } catch(e) { errors.push(name + ': ' + e); return def_; }
  }

  // -- standard page state --------------------------------------------------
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
  r.do_not_track = safe('dnt', () => navigator.doNotTrack, null);
  r.selection_text = safe('selection', () => {
    var sel = window.getSelection();
    return sel && sel.rangeCount > 0 ? sel.toString() : '';
  }, '');

  // -- Form elements state (select/input/textarea on the page) ----------------
  r.form_elements = safe('form_elements', function() {
    var forms = {};
    var elements = document.querySelectorAll('select, input:not([type=hidden]), textarea');
    for (var i = 0; i < elements.length; i++) {
      var el = elements[i];
      var key = el.id || el.name;
      if (!key) continue;
      if (el.tagName === 'SELECT') {
        var opts = [];
        for (var j = 0; j < el.options.length; j++) {
          opts.push({ value: el.options[j].value, text: el.options[j].text });
        }
        forms[key] = {
          tag: 'select',
          value: el.value,
          selectedText: el.options[el.selectedIndex] ? el.options[el.selectedIndex].text : null,
          optionCount: el.options.length,
          options: opts
        };
      } else if (el.tagName === 'TEXTAREA') {
        forms[key] = { tag: 'textarea', value: el.value };
      } else {
        var info = { tag: 'input', type: el.type || 'text', value: el.type === 'file' ? '' : el.value };
        if (el.type === 'checkbox' || el.type === 'radio') info.checked = el.checked;
        forms[key] = info;
      }
    }
    return Object.keys(forms).length > 0 ? forms : null;
  }, null);

  // -- DOM list/item visibility counts ---------------------------------------
  r.dom_counts = safe('dom_counts', function() {
    var items = document.querySelectorAll('li');
    if (items.length === 0) return null;
    var total = items.length;
    var visible = 0;
    for (var i = 0; i < items.length; i++) {
      if (items[i].offsetParent !== null || items[i].style.display !== 'none') visible++;
    }
    return { total_li: total, visible_li: visible };
  }, null);

  // -- UserAgentData brands -------------------------------------------------
  r.ua_brands = null;
  r.ua_platform = null;
  if (navigator.userAgentData) {
    r.ua_brands   = safe('ua_brands',   () => navigator.userAgentData.brands,   null);
    r.ua_platform = safe('ua_platform', () => navigator.userAgentData.platform, null);
  }

  // -- Bookmarks (only available on chrome:// pages) ------------------------
  r.bookmark_count = null;
  r.bookmarks_tree = null;
  r.bookmarks_bar = null;
  if (typeof chrome !== 'undefined' && chrome.bookmarks) {
    var bkResult = await safeAsync('bookmarks', async () => {
      var tree = await new Promise(res => chrome.bookmarks.getTree(res));
      function walk(nodes) {
        if (!nodes) return { count: 0, folders: 0 };
        var c = 0, f = 0;
        for (var n of nodes) {
          if (n.url) c++; else f++;
          var sub = walk(n.children);
          c += sub.count; f += sub.folders;
        }
        return { count: c, folders: f };
      }
      var stats = walk(tree);
      // Extract bookmarks bar structure (id "1" is always the Bookmarks Bar)
      var bar = null;
      if (tree && tree[0] && tree[0].children) {
        var barNode = tree[0].children.find(function(n) { return n.id === '1'; });
        if (barNode && barNode.children) {
          bar = barNode.children.map(function(n) {
            if (n.url) return { title: n.title, url: n.url, type: 'bookmark' };
            var folder = { title: n.title, type: 'folder', children: [] };
            if (n.children) {
              folder.children = n.children.map(function(c) {
                if (c.url) return { title: c.title, url: c.url, type: 'bookmark' };
                return { title: c.title, type: 'folder', children_count: (c.children || []).length };
              });
            }
            return folder;
          });
        }
      }
      return { count: stats.count, folders: stats.folders, tree_depth: tree.length, bar: bar };
    }, null);
    if (bkResult) {
      r.bookmark_count = bkResult.count;
      r.bookmarks_tree = { count: bkResult.count, folders: bkResult.folders, tree_depth: bkResult.tree_depth };
      r.bookmarks_bar = bkResult.bar;
    }
  }

  // -- Top sites (most visited / pinned new-tab) ----------------------------
  r.top_sites = null;
  if (typeof chrome !== 'undefined' && chrome.topSites) {
    r.top_sites = await safeAsync('topSites',
      () => new Promise(res => chrome.topSites.get(res)), null);
  }

  // -- Extensions (only on chrome:// pages with chrome.management) ----------
  r.extensions = null;
  if (typeof chrome !== 'undefined' && chrome.management && chrome.management.getAll) {
    r.extensions = await safeAsync('extensions', async () => {
      var all = await new Promise(res => chrome.management.getAll(res));
      if (!all) return null;
      return all.map(e => ({
        id: e.id,
        name: e.name,
        version: e.version,
        enabled: e.enabled,
        type: e.type,
        may_disable: e.mayDisable,
      }));
    }, null);
  }

  // -- Settings prefs (only on chrome://settings pages) ----------------------
  r.settings_prefs = null;
  if (typeof chrome !== 'undefined' && chrome.settingsPrivate && chrome.settingsPrivate.getAllPrefs) {
    r.settings_prefs = await safeAsync('settingsPrivate', async () => {
      var all = await new Promise(res => chrome.settingsPrivate.getAllPrefs(res));
      if (!all) return null;
      var result = {};
      for (var p of all) {
        if (p && p.key != null) result[p.key] = p.value;
      }
      return Object.keys(result).length > 0 ? result : null;
    }, null);
  }

  // -- Theme color scheme (Light/Dark/System mode) ----------------------------
  // Not in settingsPrivate.getAllPrefs(); read from the DOM <select> on the
  // appearance page. Values: 0=System, 1=Light, 2=Dark. null if not on
  // chrome://settings/appearance.
  r.theme_color_scheme = null;
  if (location.href.includes('chrome://settings/appearance')) {
    r.theme_color_scheme = safe('theme_color_scheme', function() {
      var ui = document.querySelector('settings-ui');
      if (!ui || !ui.shadowRoot) return null;
      var main = ui.shadowRoot.querySelector('settings-main');
      if (!main || !main.shadowRoot) return null;
      var idx = main.shadowRoot.querySelector('settings-appearance-page-index');
      if (!idx || !idx.shadowRoot) return null;
      var ap = idx.shadowRoot.querySelector('settings-appearance-page');
      if (!ap || !ap.shadowRoot) return null;
      var sel = ap.shadowRoot.querySelector('#colorSchemeModeSelect');
      if (!sel) return null;
      var v = parseInt(sel.value, 10);
      return isNaN(v) ? null : v;
    }, null);
  }

  // -- Profile name (chrome://settings/manageProfile page) --------------------
  r.profile_name = null;
  if (location.href.includes('chrome://settings/manageProfile')) {
    r.profile_name = await safeAsync('profile_name', async function() {
      // Approach 1: settingsPrivate.getPref (simplest if available)
      if (typeof chrome !== 'undefined' && chrome.settingsPrivate) {
        try {
          var pref = await new Promise(function(res) {
            chrome.settingsPrivate.getPref('profile.name', function(p) { res(p); });
          });
          if (pref && pref.value) return pref.value;
        } catch(e) { /* fall through to DOM */ }
      }
      // Approach 2: DOM traversal — find the profile name input
      var ui = document.querySelector('settings-ui');
      if (!ui || !ui.shadowRoot) return null;
      var main = ui.shadowRoot.querySelector('settings-main');
      if (!main || !main.shadowRoot) return null;
      var names = [
        'settings-manage-profile',
        'settings-manage-profile-page',
        'settings-profile-customize-page',
      ];
      var mp = null;
      for (var n of names) {
        mp = main.shadowRoot.querySelector(n);
        if (mp) break;
      }
      if (!mp) {
        var bp = main.shadowRoot.querySelector('settings-basic-page');
        if (bp && bp.shadowRoot) {
          for (var n2 of names) {
            mp = bp.shadowRoot.querySelector(n2);
            if (mp) break;
          }
        }
      }
      if (mp && typeof mp.profileName_ === 'string') return mp.profileName_;
      if (mp && mp.shadowRoot) {
        var input = mp.shadowRoot.querySelector('#profileName')
                    || mp.shadowRoot.querySelector('cr-input');
        if (input && input.value) return input.value;
      }
      return null;
    }, null);
  }

  // -- Default search engine (chrome://settings/search page) ------------------
  r.default_search_engine = null;
  if (location.href.startsWith('chrome://settings')) {
    r.default_search_engine = safe('searchEngines', function() {
      var ui = document.querySelector('settings-ui');
      if (!ui || !ui.shadowRoot) return null;
      var main = ui.shadowRoot.querySelector('settings-main');
      if (!main || !main.shadowRoot) return null;
      var spi = main.shadowRoot.querySelector('settings-search-page-index');
      if (!spi || !spi.shadowRoot) return null;
      var sp = spi.shadowRoot.querySelector('settings-search-page');
      if (!sp) return null;
      var dse = sp.defaultSearchEngine_;
      if (!dse) return null;
      return { name: dse.name, keyword: dse.keyword, url: dse.url };
    }, null);
  }

  r.errors = errors;
  return r;
})()
"""


class ChromeAdapter(Adapter):
    """State adapter for the Google Chrome browser (CDP port 9222).

    Args:
        port: CDP remote-debugging port Chrome was launched with (default 9222).
        page_url_substring: when set, attach to the first page whose URL
            contains this string rather than the default (first page target).
    """

    software: ClassVar[str] = "chrome"

    def __init__(self, port: int = 9222, *,
                 page_url_substring: str | None = None,
                 user_data_dir: str | None = None):
        self.port = port
        self.page_url_substring = page_url_substring
        self.user_data_dir = user_data_dir
        self._cdp: CDPClient | None = None

    # -- lifecycle ------------------------------------------------------------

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

    # -- snapshot -------------------------------------------------------------

    def snapshot(self) -> CanonicalState:
        if self._cdp is None:
            raise AdapterError("not connected — call connect() first")

        tabs, list_error = self._list_tabs()
        self._probe_window_bounds(tabs)
        browser_version = self._fetch_browser_version()

        try:
            page = self._cdp.evaluate(
                _CHROME_JS,
                return_by_value=True,
                await_promise=True,
                timeout=15.0,
            )
        except CDPError as e:
            raise AdapterError(f"CDP evaluate failed: {e}") from e

        if not page or not isinstance(page, dict):
            raise AdapterError(f"Chrome JS probe returned unexpected value: {page!r}")

        version_str = self._parse_chrome_version(
            page.get("user_agent"),
            page.get("ua_brands"),
            browser_version,
        )

        meta = Meta(
            software="chrome",
            app_version=version_str,
            window_title=page.get("title"),
            filename=None,
            modified=None,
        )

        loc = page.get("location") or {}
        extensions = page.get("extensions")
        site_cookies = self._probe_site_cookies(loc.get("href"))
        preferences = self._load_preferences()
        persistent = self._probe_persistent_preferences(preferences)
        bookmarks = self._probe_bookmarks_file()

        profile_name = page.get("profile_name")
        if profile_name is None:
            profile_name = persistent["profile_name"]
        theme_color_scheme = page.get("theme_color_scheme")
        if theme_color_scheme is None:
            theme_color_scheme = persistent["theme_color_scheme"]
        default_search_engine = page.get("default_search_engine")
        if default_search_engine is None:
            default_search_engine = persistent["default_search_engine"]
        bookmarks_bar = bookmarks["bookmarks_bar"]
        if bookmarks_bar is None:
            bookmarks_bar = page.get("bookmarks_bar")
        bookmark_count = bookmarks["bookmark_count"]
        if bookmark_count is None:
            bookmark_count = page.get("bookmark_count")
        bookmarks_tree = bookmarks["bookmarks_tree"]
        if bookmarks_tree is None:
            bookmarks_tree = page.get("bookmarks_tree")

        state = {
            "browser": {
                "user_agent":   page.get("user_agent"),
                "online":       page.get("online"),
                "tab_count":    len(tabs),
                "cdp_version":  browser_version,
                "do_not_track": page.get("do_not_track"),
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
                "selection_text":   page.get("selection_text", ""),
                "site_cookies":     site_cookies,
                "form_elements":    page.get("form_elements"),
                "dom_counts":       page.get("dom_counts"),
            },
            "chrome": {
                "ua_brands":      page.get("ua_brands"),
                "ua_platform":    page.get("ua_platform"),
                "bookmark_count": bookmark_count,
                "bookmarks_tree": bookmarks_tree,
                "bookmarks_bar":  bookmarks_bar,
                "top_sites":      page.get("top_sites"),
                "extensions":     extensions,
                "extension_count": len(extensions) if extensions else None,
                "settings_prefs": page.get("settings_prefs"),
                "preferences": preferences,
                "theme_color_scheme": theme_color_scheme,
                "default_search_engine": default_search_engine,
                "profile_name": profile_name,
                "safe_browsing_enabled": persistent["safe_browsing_enabled"],
                "font_sizes": persistent["font_sizes"],
                "default_font_size": persistent["default_font_size"],
                **self._probe_extension_settings(preferences),
                **self._probe_history(),
                **self._probe_flags(),
                **self._probe_zoom_levels(preferences),
                **self._probe_content_settings(preferences),
            },
        }

        extra: dict = {
            "probe_errors": page.get("errors") or [],
            "port": self.port,
        }
        if list_error:
            extra["list_error"] = list_error

        return CanonicalState.new(
            "chrome",
            meta=meta,
            state=state,
            raw=None,
            extra=extra,
        )

    # -- helpers --------------------------------------------------------------

    def _user_data_root(self) -> str:
        """Resolve the profile root used by the running Chrome installation."""
        if self.user_data_dir:
            return self.user_data_dir
        configured = os.environ.get("CHROME_SYNTH_USER_DATA")
        if configured:
            return configured

        home = os.path.expanduser("~")
        system = platform.system()
        if system == "Darwin":
            candidates = [os.path.join(home, "Library/Application Support/Google/Chrome")]
        elif system == "Windows":
            local = os.environ.get("LOCALAPPDATA", home)
            candidates = [os.path.join(local, "Google/Chrome/User Data")]
        else:
            candidates = [
                os.path.join(home, ".config/google-chrome"),
                os.path.join(home, "snap/chromium/common/chromium"),
                os.path.join(home, ".config/chromium"),
            ]
        return next((path for path in candidates if os.path.isdir(path)), candidates[0])

    def _load_preferences(self) -> dict | None:
        """Read Chrome's canonical persistent per-profile Preferences object."""
        prefs_path = os.path.join(self._user_data_root(), "Default", "Preferences")
        try:
            with open(prefs_path, encoding="utf-8") as f:
                value = json.load(f)
            return value if isinstance(value, dict) else None
        except (OSError, UnicodeError, json.JSONDecodeError):
            return None

    @staticmethod
    def _normalize_theme_color_scheme(value) -> int | None:
        if isinstance(value, str):
            normalized = value.strip().lower()
            names = {"system": 0, "default": 0, "light": 1, "dark": 2}
            if normalized in names:
                return names[normalized]
            try:
                value = int(normalized)
            except ValueError:
                return None
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            numeric = int(value)
            return numeric if numeric in {0, 1, 2} else None
        return None

    def _probe_persistent_preferences(self, prefs: dict | None = None) -> dict:
        """Normalize stable browser settings directly from Preferences.

        These values intentionally mirror the original OSWorld getters and do
        not depend on which Chrome tab happens to be attached over CDP.
        """
        if prefs is None:
            prefs = self._load_preferences()
        if prefs is None:
            return {
                "profile_name": None,
                "theme_color_scheme": None,
                "safe_browsing_enabled": None,
                "font_sizes": None,
                "default_font_size": None,
                "default_search_engine": None,
            }

        theme = prefs.get("browser", {}).get("theme", {})
        raw_scheme = theme.get("color_scheme2", theme.get("color_scheme"))
        color_scheme = self._normalize_theme_color_scheme(raw_scheme)
        system_theme = prefs.get("extensions", {}).get("theme", {}).get(
            "system_theme"
        )
        if system_theme in {0, "0", False}:
            color_scheme = 1
        elif color_scheme is None:
            color_scheme = 0

        safe_browsing = prefs.get("safebrowsing", {})
        safe_browsing_enabled = bool(
            safe_browsing.get("enhanced", False)
            or safe_browsing.get("enabled", False)
        )

        default_fonts = {
            "default_fixed_font_size": 13,
            "default_font_size": 16,
            "minimum_font_size": 13,
        }
        raw_fonts = prefs.get("webkit", {}).get("webprefs")
        font_sizes = dict(default_fonts)
        if isinstance(raw_fonts, dict):
            font_sizes.update(raw_fonts)

        template = (
            prefs.get("default_search_provider_data", {})
            .get("template_url_data", {})
        )
        if not isinstance(template, dict):
            template = {}
        default_search_engine = {
            "name": template.get("short_name", "Google"),
            "keyword": template.get("keyword"),
            "url": template.get("url"),
        }

        return {
            "profile_name": prefs.get("profile", {}).get("name"),
            "theme_color_scheme": color_scheme,
            "safe_browsing_enabled": safe_browsing_enabled,
            "font_sizes": font_sizes,
            "default_font_size": font_sizes.get("default_font_size"),
            "default_search_engine": default_search_engine,
        }

    def _probe_bookmarks_file(self) -> dict:
        """Read bookmark state from Chrome's canonical Bookmarks JSON file."""
        path = os.path.join(self._user_data_root(), "Default", "Bookmarks")
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, UnicodeError, json.JSONDecodeError):
            return {
                "bookmark_count": None,
                "bookmarks_tree": None,
                "bookmarks_bar": None,
            }

        roots = data.get("roots", {}) if isinstance(data, dict) else {}
        bar = roots.get("bookmark_bar", {}) if isinstance(roots, dict) else {}

        def normalize(node: dict) -> dict:
            if node.get("type") == "url" or node.get("url"):
                return {
                    "title": node.get("name", ""),
                    "url": node.get("url"),
                    "type": "bookmark",
                }
            return {
                "title": node.get("name", ""),
                "type": "folder",
                "children": [
                    normalize(child)
                    for child in node.get("children", [])
                    if isinstance(child, dict)
                ],
            }

        count = 0
        folders = 0
        max_depth = 0

        def walk(node, depth: int = 0) -> None:
            nonlocal count, folders, max_depth
            if not isinstance(node, dict):
                return
            max_depth = max(max_depth, depth)
            if node.get("type") == "url" or node.get("url"):
                count += 1
                return
            folders += 1
            for child in node.get("children", []):
                walk(child, depth + 1)

        for root in roots.values() if isinstance(roots, dict) else []:
            walk(root)

        children = bar.get("children", []) if isinstance(bar, dict) else []
        return {
            "bookmark_count": count,
            "bookmarks_tree": {
                "count": count,
                "folders": folders,
                "tree_depth": max_depth,
            },
            "bookmarks_bar": [
                normalize(child) for child in children if isinstance(child, dict)
            ],
        }

    def _probe_extension_settings(self, prefs: dict | None = None) -> dict:
        """Read stable per-extension install state from the profile Preferences."""
        if prefs is None:
            prefs = self._load_preferences()
        if prefs is None:
            return {"extension_settings": None}
        try:
            raw_settings = prefs.get("extensions", {}).get("settings", {})
            if not isinstance(raw_settings, dict):
                return {"extension_settings": None}

            settings: dict[str, dict] = {}
            for extension_id, raw in raw_settings.items():
                if not isinstance(raw, dict):
                    continue
                state = raw.get("state")
                allow_file_access = raw.get("newAllowFileAccess")
                if allow_file_access is None:
                    allow_file_access = raw.get("allowFileAccess")
                settings[str(extension_id)] = {
                    "path": raw.get("path"),
                    "state": state,
                    "enabled": state == 1 if isinstance(state, int) else None,
                    "location": raw.get("location"),
                    "from_webstore": raw.get("from_webstore"),
                    "allow_file_access": (
                        bool(allow_file_access)
                        if isinstance(allow_file_access, bool)
                        else None
                    ),
                }
            return {"extension_settings": settings}
        except (AttributeError, TypeError):
            return {"extension_settings": None}

    def _probe_window_bounds(self, tabs: list[dict]) -> None:
        """Enrich each tab entry with window_id and window_bounds via CDP Browser domain."""
        if not self._cdp:
            return
        seen: dict[int, dict] = {}
        for tab in tabs:
            tid = tab.get("id")
            if not tid:
                continue
            try:
                r = self._cdp.send_command(
                    "Browser.getWindowForTarget", {"targetId": tid}, timeout=3.0,
                )
                wid = r.get("windowId")
                if wid is None:
                    continue
                if wid not in seen:
                    br = self._cdp.send_command(
                        "Browser.getWindowBounds", {"windowId": wid}, timeout=3.0,
                    )
                    seen[wid] = br.get("bounds", {})
                tab["window_id"] = wid
                b = seen[wid]
                tab["window_bounds"] = {
                    "left": b.get("left"),
                    "top": b.get("top"),
                    "width": b.get("width"),
                    "height": b.get("height"),
                    "state": b.get("windowState", "normal"),
                }
            except CDPError:
                pass

    def _probe_site_cookies(self, page_url: str | None) -> dict | None:
        """Read cookies for the current page URL via CDP Network.getCookies."""
        if not page_url or self._cdp is None:
            return None
        try:
            result = self._cdp.send_command(
                "Network.getCookies", {"urls": [page_url]}, timeout=5.0,
            )
            cookies = result.get("cookies", [])
            return {c["name"]: c["value"] for c in cookies if "name" in c}
        except CDPError:
            return None

    def _probe_flags(self) -> dict:
        """Read enabled_labs_experiments from Local State JSON.

        Returns dict with keys ready to merge into state["chrome"]:
          flags_experiments: {flag_name: option_index} for each non-default flag
        """
        user_data = self._user_data_root()
        ls_path = os.path.join(user_data, "Local State")
        if not os.path.exists(ls_path):
            return {"flags_experiments": None}
        try:
            with open(ls_path, encoding="utf-8") as f:
                local_state = json.load(f)
            raw = local_state.get("browser", {}).get(
                "enabled_labs_experiments", [])
            flags: dict[str, int] = {}
            for entry in raw:
                if "@" in entry:
                    name, _, idx = entry.rpartition("@")
                    try:
                        flags[name] = int(idx)
                    except ValueError:
                        flags[name] = 0
            return {"flags_experiments": flags if flags else {}}
        except Exception:
            return {"flags_experiments": None}

    def _probe_content_settings(self, prefs: dict | None = None) -> dict:
        """Read notification content settings from the Preferences JSON file.

        Returns dict with keys ready to merge into state["chrome"]:
          notification_setting: default notification behavior (1=ask, 2=block)
          notification_exceptions: {domain: "allow"|"block"} per-site overrides
        """
        if prefs is None:
            prefs = self._load_preferences()
        if prefs is None:
            return {"notification_setting": None, "notification_exceptions": None}
        try:
            defaults = prefs.get("profile", {}).get(
                "default_content_setting_values", {})
            notif_default = defaults.get("notifications")

            raw_exceptions = (
                prefs.get("profile", {})
                .get("content_settings", {})
                .get("exceptions", {})
                .get("notifications", {})
            )
            exceptions: dict[str, str] = {}
            _SETTING_MAP = {1: "allow", 2: "block"}
            for pattern, info in raw_exceptions.items():
                if not isinstance(info, dict):
                    continue
                setting_val = info.get("setting")
                if setting_val not in _SETTING_MAP:
                    continue
                domain = pattern.replace("[*.]", "").rstrip(",*").rstrip(",")
                if domain:
                    exceptions[domain] = _SETTING_MAP[setting_val]
            return {
                "notification_setting": notif_default,
                "notification_exceptions": exceptions if exceptions else {},
            }
        except Exception:
            return {"notification_setting": None, "notification_exceptions": None}

    def _probe_zoom_levels(self, prefs: dict | None = None) -> dict:
        """Read per-host zoom levels from the Preferences JSON file.

        Returns dict with key ready to merge into state["chrome"]:
          zoom_levels: {host: zoom_percent} e.g. {"en.wikipedia.org": 150}
        """
        import math
        if prefs is None:
            prefs = self._load_preferences()
        if prefs is None:
            return {"zoom_levels": None}
        try:
            raw = prefs.get("profile", {}).get("per_host_zoom_levels", {})
            zoom: dict[str, int] = {}
            for _partition, hosts in raw.items():
                if not isinstance(hosts, dict):
                    continue
                for host_key, info in hosts.items():
                    if not isinstance(info, dict):
                        continue
                    level = info.get("zoom_level")
                    if level is not None:
                        try:
                            factor = 1.2 ** level
                            host = host_key.split(",")[0]
                            zoom[host] = round(factor * 100)
                        except Exception:
                            pass
            return {"zoom_levels": zoom if zoom else {}}
        except Exception:
            return {"zoom_levels": None}

    def _probe_history(self) -> dict:
        """Read history metadata from the profile's History SQLite database.

        Returns dict with keys ready to merge into state["chrome"]:
          history_url_count: total unique URLs in history
          history_domains: {domain: visit_count} for every domain
        """
        user_data = self._user_data_root()
        db_path = os.path.join(user_data, "Default", "History")
        if not os.path.exists(db_path):
            return {"history_url_count": None, "history_domains": None}
        try:
            conn = sqlite3.connect(
                f"file:{db_path}?immutable=1", uri=True, timeout=2,
            )
            url_count = conn.execute("SELECT COUNT(*) FROM urls").fetchone()[0]
            rows = conn.execute("SELECT url, visit_count FROM urls").fetchall()
            conn.close()
            domains: dict[str, int] = {}
            for url, vc in rows:
                try:
                    host = urlparse(url).netloc
                    if host:
                        if host.startswith("www."):
                            host = host[4:]
                        domains[host] = domains.get(host, 0) + (vc or 1)
                except Exception:
                    pass
            return {
                "history_url_count": url_count,
                "history_domains": domains,
            }
        except Exception:
            return {"history_url_count": None, "history_domains": None}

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
    def _parse_chrome_version(
        ua: str | None,
        ua_brands: list | None,
        cdp_version: dict | None,
    ) -> str | None:
        if ua_brands:
            for brand in ua_brands:
                if isinstance(brand, dict) and brand.get("brand") == "Google Chrome":
                    return f"Chrome/{brand.get('version', '?')}"

        if cdp_version and cdp_version.get("Browser"):
            return cdp_version["Browser"]

        if ua:
            for marker in ("Chrome/", "Chromium/"):
                i = ua.find(marker)
                if i >= 0:
                    tail = ua[i + len(marker):]
                    ver = tail.split(" ", 1)[0]
                    return marker.rstrip("/") + " " + ver

        return None
