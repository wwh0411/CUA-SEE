# Brave Browser State Catalog

**Adapter:** `state_hooks/brave/adapter.py`  
**Transport:** Chrome DevTools Protocol (CDP), HTTP `/json` + WebSocket  
**Default port:** 9228  
**Software string:** `"brave"`

---

## How to launch Brave with CDP

```bash
# macOS
open -a "Brave Browser" --args --remote-debugging-port=9228 --remote-allow-origins=*

# Linux
brave-browser --remote-debugging-port=9228 --remote-allow-origins=*
```

---

## State namespaces

### `meta` — top-level metadata

| Field | Type | Notes |
|-------|------|-------|
| `meta.software` | `"brave"` | constant |
| `meta.app_version` | `str \| None` | Brave version from `userAgentData.brands`, e.g. `"Brave/147"`, or CDP `/json/version` e.g. `"Chrome/147.0.7727.137"` |
| `meta.window_title` | `str \| None` | title of the attached tab |
| `meta.filename` | `None` | browsers have no "open document" concept |
| `meta.modified` | `None` | not applicable |

---

### `state.browser` — browser-level summary

| Field | Type | Notes |
|-------|------|-------|
| `state.browser.user_agent` | `str` | UA string (does NOT contain "Brave" — use `state.brave.ua_brands`) |
| `state.browser.online` | `bool` | `navigator.onLine` |
| `state.browser.tab_count` | `int` | number of open `page` targets in CDP `/json` |
| `state.browser.cdp_version` | `dict \| None` | raw `/json/version` response: keys `Browser`, `Protocol-Version`, `User-Agent`, `V8-Version`, `WebKit-Version` |

---

### `state.tabs` — list of all open page tabs

Each entry:

| Field | Type | Notes |
|-------|------|-------|
| `id` | `str` | CDP target id |
| `url` | `str` | full URL |
| `title` | `str` | page title |
| `type` | `"page"` | always `"page"` |
| `favicon_url` | `str \| None` | favicon URL (from CDP, often `null`) |
| `attached` | `bool` | whether CDP has a WebSocket debugger URL for this tab |

---

### `state.active` — foreground tab probe

Captured by running `_BRAVE_JS` in the attached tab via `Runtime.evaluate`.

| Field | Type | Notes |
|-------|------|-------|
| `state.active.url` | `str` | `location.href` |
| `state.active.origin` | `str` | `location.origin` |
| `state.active.pathname` | `str` | `location.pathname` |
| `state.active.title` | `str` | `document.title` |
| `state.active.referrer` | `str` | `document.referrer` |
| `state.active.has_focus` | `bool \| None` | `document.hasFocus()` |
| `state.active.visibility_state` | `str` | `document.visibilityState`: `"visible"`, `"hidden"`, `"prerender"` |
| `state.active.scroll` | `{x: int, y: int}` | `window.scrollX / scrollY` |
| `state.active.viewport` | `{w: int, h: int, dpr: float}` | `innerWidth / innerHeight / devicePixelRatio` |
| `state.active.history_length` | `int` | `history.length` |
| `state.active.cookies_count` | `int` | number of cookie key=value pairs in `document.cookie` |

---

### `state.brave` — Brave-specific state

All sub-fields come from Brave WebUI APIs injected into the new-tab page.
On a regular `https://` page these APIs are **not exposed** and fields will be `null`.
The adapter attaches to whatever page target CDP picks (usually the active tab).

#### `state.brave` top-level

| Field | Type | Notes |
|-------|------|-------|
| `state.brave.is_brave` | `bool \| None` | `await navigator.brave.isBrave()` — always `true` in Brave, `false/null` elsewhere |
| `state.brave.ua_brands` | `list[{brand: str, version: str}] \| None` | `navigator.userAgentData.brands` — contains `{"brand": "Brave", "version": "147"}` |
| `state.brave.ua_platform` | `str \| None` | `navigator.userAgentData.platform` — e.g. `"macOS"` |
| `state.brave.bookmark_count` | `int \| None` | total number of bookmarked URLs (folders excluded), from `chrome.bookmarks.getTree()`. `null` on non-privileged pages. |
| `state.brave.top_sites` | `list[{url: str, title: str}] \| None` | pinned new-tab speed-dial sites from `chrome.topSites.get()`. `null` on non-privileged pages, empty list if no pins. |

#### `state.brave.rewards` — Brave Rewards

Only populated from the new-tab/rewards WebUI. `null` on regular pages.

| Field | Type | Notes |
|-------|------|-------|
| `state.brave.rewards.enabled` | `bool \| None` | `chrome.braveRewards.getRewardsEnabled()` — `true` if user has enabled Rewards |
| `state.brave.rewards.supported` | `bool \| None` | `chrome.braveRewards.isSupported()` — `true` if Rewards is available in this build/region |
| `state.brave.rewards.initialized` | `bool \| None` | `chrome.braveRewards.isInitialized()` — `true` if the Rewards wallet has been set up |

---

### `extra` — adapter diagnostics

| Field | Type | Notes |
|-------|------|-------|
| `extra.probe_errors` | `list[str]` | JS errors from the page probe; empty means clean |
| `extra.port` | `int` | CDP port used (default 9228) |
| `extra.list_error` | `str` | set if `/json` tab listing failed |

---

## Known gaps / limitations

| Gap | Reason |
|-----|--------|
| **Brave Shields per-tab stats** (ad/tracker block counts, shield on/off) | Not exposed via any stable JS API in page context. The Shields panel uses internal mojo IPC accessible only to the privileged `chrome-extension://mnojpmjdmbbfmejpflffifhffcmidifd` extension. Would require attaching to that extension's background page via CDP — not supported by standard CDP `/json` listing. |
| **Brave Rewards wallet balance** | `chrome.braveRewards.fetchBalance()` is a callback API but returns `null` when wallet is uninitialized; requires the user to have created a Rewards wallet. |
| **Private/Tor windows** | CDP only exposes "normal" tabs. Private browsing tabs do not appear in `/json` output. |
| **Chrome tabs/windows API** | `chrome.tabs` and `chrome.windows` are NOT available in page context — only in extension background contexts. Tab enumeration uses CDP HTTP `/json` instead. |
| **Brave News feed state** | No stable JS API; internal component only. |
| **Brave VPN connection status** | C++ component, no JS surface. |
| **Download history** | Requires reading SQLite `History` database — locked while browser is open. |
