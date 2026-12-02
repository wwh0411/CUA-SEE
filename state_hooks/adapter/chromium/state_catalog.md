# Chromium-family State Catalog

The Chromium browser engine — and every desktop browser built on it
(Chrome, Brave, Edge, Vivaldi, Opera) — speaks the Chrome DevTools Protocol
when launched with `--remote-debugging-port=N`. We attach via the existing
`core/transports/cdp.py` and pull two surfaces per snapshot:

1. **Page list** from CDP's HTTP control endpoint `/json` — that lists every
   open tab with id, URL, title, and attach status.

2. **Foreground-tab JS state** via one `Runtime.evaluate` on the first page
   (or the page whose URL matches `page_url_substring` if you set that
   constructor argument) — gives URL, title, scroll, viewport, focus,
   visibility, cookie count, user-agent.

Launch the browser yourself; pass `--remote-debugging-port=9222`. Use the
`variant=` constructor argument to label the snapshot ("chrome", "brave",
"edge"); the wire protocol is identical.

---

## Snapshot shape

```
CanonicalState
├── meta
│   ├── software : <variant>
│   ├── app_version : "Brave 1.x" / "Chrome 120.x" (from UA)
│   ├── window_title : document.title of foreground tab
│   └── filename : null
├── state
│   ├── browser : { user_agent, online, tab_count }
│   ├── tabs    : [ { id, url, title, favicon_url, attached, type } ]
│   └── active  : { url, origin, pathname, title, referrer, has_focus,
│                   visibility_state, scroll{x,y}, viewport{w,h,dpr},
│                   cookies_count }
├── raw  : null
└── extra
    ├── probe_errors : [str]
    └── list_error   : str?      tab listing HTTP failure
```

`raw` is null — there is no single canonical save form for a browsing
session. (Chromium's `Session*` files on disk are binary and locked while
the browser is running; if a task needs them, the user must close the
browser or run with `--user-data-dir=COPY`.)

## `state.browser`

| Field        | Source                          | Notes |
|--------------|----------------------------------|-------|
| `user_agent` | `navigator.userAgent`           | full UA string |
| `online`     | `navigator.onLine`              | bool |
| `tab_count`  | `len(state.tabs)`               | |

## `state.tabs`

| Field         | Source                          | Notes |
|---------------|----------------------------------|-------|
| `id`          | `/json[].id`                    | CDP target id |
| `url`         | `/json[].url`                   | |
| `title`       | `/json[].title`                 | |
| `favicon_url` | `/json[].faviconUrl`            | nullable |
| `attached`    | derived: `bool(webSocketDebuggerUrl)` | true when DevTools can attach |
| `type`        | always `"page"`                 | extensions/service workers filtered out |

## `state.active`

The "foreground tab" — by default the first page CDP returns; pass
`page_url_substring=` to force a specific page.

| Field             | Source                          | Notes |
|-------------------|----------------------------------|-------|
| `url`             | `location.href`                 | |
| `origin`          | `location.origin`               | |
| `pathname`        | `location.pathname`             | |
| `title`           | `document.title`                | |
| `referrer`        | `document.referrer`             | |
| `has_focus`       | `document.hasFocus()`           | bool |
| `visibility_state`| `document.visibilityState`      | `visible`/`hidden`/`prerender` |
| `scroll`          | `{x: scrollX, y: scrollY}`      | |
| `viewport`        | `{w, h, dpr}`                   | window inner size + device pixel ratio |
| `cookies_count`   | `document.cookie.split(';').length` | rough; doesn't include HttpOnly |

---

## Task patterns → fields

| Task type                                              | Fields |
|--------------------------------------------------------|--------|
| "open the URL X"                                       | `tabs[].url`, `active.url` |
| "navigate to GitHub"                                   | `active.url` host, `active.title` |
| "have at least N tabs open"                            | `browser.tab_count` |
| "scroll the page"                                      | `active.scroll.y` |
| "focus the window"                                     | `active.has_focus`, `active.visibility_state` |
| "the page is online (not offline mode)"                | `browser.online` |
| "close a tab matching X"                               | absence of `tabs[].url` substring |

---

## What is NOT captured

- **History, downloads, cookies, bookmarks** — these live in profile-level
  SQLite (`History`, `Cookies`, `Bookmarks` JSON), locked while running.
  Take a copy via `--user-data-dir=COPY` and read with the `sqlite_ro`
  transport if a task needs them.
- **Per-tab DOM beyond the foreground one.** We attach to one target per
  snapshot to keep latency low. To probe non-foreground tabs, construct a
  second `ChromiumAdapter` with `page_url_substring=` set.
- **Browser settings / preferences UI.** Lives in `chrome://settings`
  which itself is a tab — you can attach there if you really need it.
- **Extension state** beyond what `chrome.runtime` exposes to the page.
- **Incognito tab contents.** Even with `--remote-debugging-port` set,
  incognito targets are intentionally hidden.

## How to extend

Edit `_TAB_JS` in `adapter.py` to add a field on the active tab, and add
the field to the catalog. For state from other CDP domains (Network,
DOM, Page), call `self._cdp.evaluate(...)` with a different expression or
extend the transport with a typed wrapper.
