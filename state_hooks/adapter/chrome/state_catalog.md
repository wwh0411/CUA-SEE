# Chrome Browser State Catalog

**Adapter:** `state_hooks/adapter/chrome/adapter.py`  
**Transport:** Chrome DevTools Protocol (CDP), HTTP `/json` + WebSocket  
**Default port:** 9222  
**Software string:** `"chrome"`

---

## How to launch Chrome with CDP

```bash
# macOS
/Applications/Google\ Chrome.app/Contents/MacOS/Google\ Chrome \
  --remote-debugging-port=9222 --remote-allow-origins='*'

# Linux
google-chrome --remote-debugging-port=9222 --remote-allow-origins='*'
```

**Important:** Chrome enforces single-instance. Kill the existing instance
first, or pass the debug flag before any Chrome process starts. `open -a`
on macOS is unreliable for forwarding `--args`.

---

## Snapshot shape

```
CanonicalState
├── meta
│   ├── software      : "chrome"
│   ├── app_version   : "Chrome/137" (from userAgentData.brands) or
│   │                   "Chrome/137.0.7151.68" (from /json/version)
│   ├── window_title  : document.title of attached tab
│   ├── filename      : null
│   └── modified      : null
├── state
│   ├── browser       : { user_agent, online, tab_count, cdp_version, do_not_track }
│   ├── tabs          : [ { id, url, title, type, favicon_url, attached,
│   │                       window_id, window_bounds } ]
│   ├── active        : { url, origin, pathname, title, referrer, has_focus,
│   │                     visibility_state, scroll, viewport, history_length,
│   │                     cookies_count }
│   └── chrome        : { ua_brands, ua_platform, bookmark_count,
│                         bookmarks_tree, bookmarks_bar, top_sites,
│                         extensions, extension_count, extension_settings,
│                         settings_prefs, preferences,
│                         theme_color_scheme, default_search_engine,
│                         profile_name, safe_browsing_enabled,
│                         font_sizes, default_font_size,
│                         flags_experiments, notification_setting,
│                         notification_exceptions }
├── raw  : null
└── extra
    ├── probe_errors  : [str]
    ├── port          : int
    └── list_error    : str?
```

---

## `meta` — top-level metadata

| Field | Type | Notes |
|-------|------|-------|
| `meta.software` | `"chrome"` | constant |
| `meta.app_version` | `str \| None` | Chrome version from `userAgentData.brands` e.g. `"Chrome/137"`, or CDP `/json/version` e.g. `"Chrome/137.0.7151.68"` |
| `meta.window_title` | `str \| None` | title of the attached tab |
| `meta.filename` | `None` | browsers have no "open document" concept |
| `meta.modified` | `None` | not applicable |

---

## `state.browser` — browser-level summary

| Field | Type | Source | Notes |
|-------|------|--------|-------|
| `user_agent` | `str` | `navigator.userAgent` | full UA string |
| `online` | `bool` | `navigator.onLine` | |
| `tab_count` | `int` | `len(state.tabs)` | number of open page targets |
| `cdp_version` | `dict \| None` | `/json/version` | keys: `Browser`, `Protocol-Version`, `User-Agent`, `V8-Version`, `WebKit-Version` |
| `do_not_track` | `str \| None` | `navigator.doNotTrack` | `"1"` when DNT enabled, `null` or `"0"` when disabled |

---

## `state.tabs` — list of all open page tabs

Each entry:

| Field | Type | Source | Notes |
|-------|------|--------|-------|
| `id` | `str` | `/json[].id` | CDP target id |
| `url` | `str` | `/json[].url` | full URL |
| `title` | `str` | `/json[].title` | page title |
| `type` | `"page"` | `/json[].type` | extensions/workers filtered out |
| `favicon_url` | `str \| None` | `/json[].faviconUrl` | often null |
| `attached` | `bool` | derived | `bool(webSocketDebuggerUrl)` |
| `window_id` | `int \| None` | CDP `Browser.getWindowForTarget` | OS window identifier; tabs in the same window share the same id |
| `window_bounds` | `{left, top, width, height, state} \| None` | CDP `Browser.getWindowBounds` | Window position/size in screen pixels. `state` is `"normal"`, `"minimized"`, `"maximized"`, or `"fullscreen"`. `null` if Browser domain call fails. |

---

## `state.active` — foreground tab probe

Captured by running `_CHROME_JS` in the attached tab via `Runtime.evaluate`.

| Field | Type | Source | Notes |
|-------|------|--------|-------|
| `url` | `str` | `location.href` | |
| `origin` | `str` | `location.origin` | |
| `pathname` | `str` | `location.pathname` | |
| `title` | `str` | `document.title` | |
| `referrer` | `str` | `document.referrer` | |
| `has_focus` | `bool \| None` | `document.hasFocus()` | |
| `visibility_state` | `str` | `document.visibilityState` | `"visible"`, `"hidden"`, `"prerender"` |
| `scroll` | `{x: int, y: int}` | `window.scrollX / scrollY` | |
| `viewport` | `{w: int, h: int, dpr: float}` | `innerWidth / innerHeight / devicePixelRatio` | |
| `history_length` | `int` | `history.length` | |
| `cookies_count` | `int` | `document.cookie.split(';').length` | rough; excludes HttpOnly |
| `site_cookies` | `dict[str, str] \| None` | CDP `Network.getCookies` | name→value map of all cookies for the current page URL (includes HttpOnly). `null` if CDP call fails. Useful for verifying site-specific preferences stored in cookies (e.g. Google PREF cookie). |
| `selection_text` | `str` | `window.getSelection().toString()` | Currently selected text on the page. Non-empty when text is highlighted or after `window.find()` matches. Empty string when nothing selected. |
| `form_elements` | `dict[str, dict] \| None` | DOM `querySelectorAll('select, input, textarea')` | Map of element id/name → element state. For `<select>`: `{tag:"select", value, selectedText, optionCount, options:[{value, text}]}`. For `<input>`: `{tag:"input", type, value, checked?}`. For `<textarea>`: `{tag:"textarea", value}`. `null` if no form elements found. Works on any page. |
| `dom_counts` | `{total_li: int, visible_li: int} \| None` | DOM `querySelectorAll('li')` | Count of all `<li>` elements vs visible ones (not hidden via display:none or detached from layout). `null` if no `<li>` elements on the page. Useful for verifying list filtering, search results, show/hide tasks. |

---

## `state.chrome` — Chrome-specific state

Fields use Chrome WebUI APIs where available and the canonical profile files
(`Preferences`, `Bookmarks`, `History`, and `Local State`) for persistent
browser state. File-backed fields work regardless of the attached tab.

| Field | Type | Source | Notes |
|-------|------|--------|-------|
| `ua_brands` | `list[{brand, version}] \| None` | `navigator.userAgentData.brands` | contains `{"brand": "Google Chrome", "version": "137"}` |
| `ua_platform` | `str \| None` | `navigator.userAgentData.platform` | e.g. `"macOS"` |
| `bookmark_count` | `int \| None` | `chrome.bookmarks.getTree()` or profile `Bookmarks` JSON | total bookmark URLs, folders excluded; file fallback works on regular pages |
| `bookmarks_tree` | `{count, folders, tree_depth} \| None` | WebUI API or profile `Bookmarks` JSON | summary statistics with recursive folder depth |
| `bookmarks_bar` | `list[{title, type, url?, children?}] \| None` | WebUI API or profile `Bookmarks` JSON | Recursive structured contents of the Bookmarks Bar; file fallback works on any page |
| `top_sites` | `list[{url, title}] \| None` | `chrome.topSites.get()` | most-visited / pinned sites. `null` on non-privileged pages |
| `extensions` | `list[{id, name, version, enabled, type, may_disable}] \| None` | `chrome.management.getAll()` | all installed extensions. `null` on non-privileged pages |
| `extension_count` | `int \| None` | derived | `len(extensions)` when available |
| `extension_settings` | `dict[id, {path, state, enabled, location, from_webstore, allow_file_access}] \| None` | Profile `Preferences` JSON (`extensions.settings`) | Persistent per-extension settings keyed by extension ID. `path` preserves Chrome's stored install path; `state==1`/`enabled=true` means enabled; `allow_file_access` normalizes current `newAllowFileAccess` and legacy `allowFileAccess`. Empty dict means no stored extensions; `null` means Preferences is unavailable or malformed. Read directly from disk and does not require a privileged tab. |
| `settings_prefs` | `dict \| None` | `chrome.settingsPrivate.getAllPrefs()` | key→value map of Chrome preferences. Only available on `chrome://settings/*` pages; `null` elsewhere. Common keys: `safebrowsing.enabled`, `safebrowsing.enhanced`, `enable_do_not_track`, `homepage_is_newtabpage` |
| `preferences` | `dict \| None` | Profile `Preferences` JSON | Complete persistent per-profile preference object. Available on any tab; `null` only when the profile file is missing or malformed. |
| `theme_color_scheme` | `int \| None` | appearance DOM, fallback `Preferences.browser.theme.color_scheme2/color_scheme` | `0` = System, `1` = Light, `2` = Dark. The persistent fallback also mirrors Linux `extensions.theme.system_theme`. |
| `default_search_engine` | `{name, keyword, url} \| None` | search settings WebUI, fallback `Preferences.default_search_provider_data.template_url_data` | Current default search engine; persistent fallback works on any page. |
| `profile_name` | `str \| None` | manage-profile WebUI, fallback `Preferences.profile.name` | Current profile display name; persistent fallback works on any page. |
| `safe_browsing_enabled` | `bool \| None` | `Preferences.safebrowsing.enabled/enhanced` | True when standard or enhanced Safe Browsing is enabled; mirrors the original OSWorld getter. |
| `font_sizes` | `dict \| None` | `Preferences.webkit.webprefs` | Persistent Chrome font preferences, with Chrome/OSWorld defaults filled when individual keys are absent. |
| `default_font_size` | `int \| None` | `font_sizes.default_font_size` | Normalized convenience field for the default proportional font size. |
| `history_url_count` | `int \| None` | Profile `History` SQLite (`urls` table) | Total unique URLs in browsing history. Read directly from the profile's SQLite database (read-only mode). `null` if the database is missing or locked. |
| `history_domains` | `dict[str, int] \| None` | Profile `History` SQLite (`urls` table) | Map of domain → total visit count across all URLs for that domain. `www.` prefix stripped. Covers ALL history, not just recent. `null` if database unavailable. |
| `flags_experiments` | `dict[str, int] \| None` | `Local State` JSON (`browser.enabled_labs_experiments`) | Map of flag_name → option_index for each non-default Chrome flag. Option values: `1` = Enabled, `2` = Disabled (for boolean flags); some flags have more options. Flags at their default value (not in `Local State`) are absent from this dict. Empty dict `{}` means no flags are modified. `null` if `Local State` file not found. Does NOT require any specific chrome:// page — reads directly from disk. |
| `zoom_levels` | `dict[str, int] \| None` | `Preferences` JSON (`profile.per_host_zoom_levels`) | Map of host → zoom percentage for each host with a non-default zoom level. E.g. `{"en.wikipedia.org": 150}` means 150% zoom. Empty dict `{}` means no per-host zoom overrides. `null` if Preferences file not found. Does NOT require any specific chrome:// page — reads directly from disk. Chrome stores zoom internally as `log(factor)/log(1.2)`; this field converts to integer percentage. |
| `notification_setting` | `int \| None` | `Preferences` JSON (`profile.default_content_setting_values.notifications`) | Default notification behavior: `1` = Ask (sites can ask to send notifications), `2` = Block (don't allow sites to send notifications). `null` if Preferences file not found. Does NOT require any specific chrome:// page — reads directly from disk. |
| `notification_exceptions` | `dict[str, str] \| None` | `Preferences` JSON (`profile.content_settings.exceptions.notifications`) | Map of domain → `"allow"` or `"block"` for per-site notification overrides. E.g. `{"calendar.google.com": "allow"}`. Empty dict `{}` means no per-site exceptions. `null` if Preferences file not found. Does NOT require any specific chrome:// page — reads directly from disk. |

---

## `extra` — adapter diagnostics

| Field | Type | Notes |
|-------|------|-------|
| `probe_errors` | `list[str]` | JS errors from the page probe; empty means clean |
| `port` | `int` | CDP port used (default 9223) |
| `list_error` | `str` | set if `/json` tab listing failed |

---

## Task patterns -> fields

| Task type | Fields |
|-----------|--------|
| "open URL X" | `tabs[].url`, `active.url` |
| "navigate to GitHub" | `active.url` host, `active.title` |
| "have at least N tabs open" | `browser.tab_count` |
| "scroll the page" | `active.scroll.y` |
| "focus the window" | `active.has_focus`, `active.visibility_state` |
| "install extension X" | `chrome.extensions[].name` |
| "load unpacked extension from path X" | an entry in `chrome.extension_settings` with `path == X` |
| "enable/disable extension" | `chrome.extensions[].enabled` |
| "allow extension access to file URLs" | matching `chrome.extension_settings[<id>].allow_file_access` |
| "add a bookmark" | `chrome.bookmark_count` (pre vs post diff), `chrome.bookmarks_bar` |
| "create bookmark folder" | `chrome.bookmarks_bar` (check for folder with matching title) |
| "bookmark into specific folder" | `chrome.bookmarks_bar` (find folder, check children) |
| "enable Do Not Track" | `browser.do_not_track` ("1" when on) |
| "enable/disable Safe Browsing" | `chrome.safe_browsing_enabled` |
| "change Chrome setting X" | `chrome.preferences` for persistent state; `chrome.settings_prefs` for live settings WebUI state |
| "switch to light/dark mode" | `chrome.theme_color_scheme` (0=system, 1=light, 2=dark) |
| "change default search engine" | `chrome.default_search_engine.name` |
| "rename Chrome profile" | `chrome.profile_name` |
| "change default font size" | `chrome.default_font_size`, `chrome.font_sizes` |
| "close a tab matching X" | absence of `tabs[].url` substring |
| "delete history entries for site X" | `chrome.history_domains` (check domain key absent or count=0), `chrome.history_url_count` |
| "clear browsing history" | `chrome.history_url_count` (should be 0 or greatly reduced) |
| "use Find in Page to search for X" | `active.selection_text` (equals X when `window.find(X)` matches) |
| "change Google Search results per page" | `active.site_cookies["PREF"]` (parse for `NR=<value>`) or navigate to preferences page and verify via URL |
| "verify website cookie was set" | `active.site_cookies[<cookie_name>]` — check specific cookie name and value |
| "enable/disable Chrome flag X" | `chrome.flags_experiments[<flag_name>]` — 1=enabled, 2=disabled; absent=default |
| "zoom page to N%" | `chrome.zoom_levels[<host>]` — integer zoom percentage per host, e.g. 150 for 150%. Reads from Preferences file, works from any page. |
| "add/modify/select form element" | `active.form_elements[<id>]` — element value, selected text, option count, full options list. Works on any page with form elements. |
| "verify dropdown has N options" | `active.form_elements[<select_id>].optionCount` — number of `<option>` elements in a `<select>`. |
| "check checkbox / radio state" | `active.form_elements[<id>].checked` — boolean for checkbox/radio inputs. |
| "open new window / split screen" | `tabs[].window_id` (distinct ids = separate windows), `tabs[].window_bounds` (position/size for split-screen verification) |
| "arrange windows side by side" | `tabs[].window_bounds.left`, `tabs[].window_bounds.width` — left window has left≈0, right window has left≈screen_width/2, both have similar widths |
| "block/allow notifications" | `chrome.notification_setting` — 1=ask, 2=block. `chrome.notification_exceptions` — per-site overrides {domain: "allow"\|"block"} |
| "add notification exception for site X" | `chrome.notification_exceptions["X"]` — "allow" or "block" for per-site override |
| "search/filter items in a list" | `active.dom_counts.visible_li` < `active.dom_counts.total_li` — list items filtered; combined with `active.form_elements` for search query |

---

## Known gaps / limitations

| Gap | Reason |
|-----|--------|
| **~~History~~** | ~~Locked while running.~~ **Now supported** via `history_url_count` and `history_domains` (read-only SQLite). |
| **Downloads, saved passwords** | Profile-level SQLite files (`Login Data`) are locked while Chrome is running. Use `--user-data-dir=COPY` and read the copy's SQLite. |
| **~~Per-site cookies~~** | ~~Profile-level SQLite locked.~~ **Now supported** via `active.site_cookies` (CDP `Network.getCookies`). Returns all cookies for the current page URL. |
| **Per-tab DOM beyond the foreground one** | We attach to one target per snapshot. Use `page_url_substring=` to target a specific tab. |
| **Transient, unflushed settings edits** | `preferences` reflects the last value flushed by Chrome to disk. WebUI-only transient edits may briefly require `settings_prefs`. |
| **Extension background/service worker state** | Extension APIs from background contexts are not accessible from page CDP context. |
| **Incognito tab contents** | Even with `--remote-debugging-port`, incognito targets are hidden. |
| **chrome.tabs / chrome.windows API** | Not available in page context — only in extension background. Tab enumeration uses CDP HTTP `/json` instead. |
| **Sync status** | Chrome Sync state is not exposed via any stable JS API. |
| **Profile info (partial)** | Profile avatar, signed-in account — not accessible from page context. Profile NAME is now captured via `chrome.profile_name` on `chrome://settings/manageProfile` page. |

---

## How to extend

Edit `_CHROME_JS` for active-tab/WebUI fields. Extend
`_probe_persistent_preferences()` or the relevant profile-file probe for
persistent settings, and document normalized convenience fields here. For
other CDP domains (Network, DOM, Page), extend the existing transport calls.
