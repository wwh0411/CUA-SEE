# Thunderbird State Catalog

## Runtime / Transport

**Protocol**: Mozilla Marionette WebDriver (TCP, port 2828)
**Context**: Chrome (privileged) — gives access to XPCOM services, XUL documents,
  and Thunderbird-specific JS modules (MailServices, Services.prefs, etc.)
**Launch flags**: `--marionette -remote-allow-system-access`

> **Manual start requirement**: Launch Thunderbird with both flags. Without
> `-remote-allow-system-access`, switching to chrome context raises
> "System access is required". Without `--marionette`, port 2828 is not opened.

**Linux / Ubuntu**: `thunderbird --marionette -remote-allow-system-access`
**macOS**: `/Applications/Thunderbird.app/Contents/MacOS/thunderbird --marionette -remote-allow-system-access`

The adapter connects once, creates a Marionette WebDriver session, and switches to
the chrome context. All subsequent snapshots reuse the same session. The probe script
runs as a single `ExecuteScript` call — one round-trip per snapshot.

> **Marionette note**: ExecuteScript requires a direct top-level `return` statement.
> IIFE (`(function(){...})()`) does NOT return values — the wrapper wraps the entire
> body, so the inner IIFE return is discarded. Always use `const ret = {}; ... return ret;`.

## Snapshot Shape

```
CanonicalState
├── software: "thunderbird"
├── meta
│   ├── software: "thunderbird"
│   ├── app_version: str  (e.g. "151.0")
│   └── window_title: None
├── state
│   ├── app { version, platform_version, build_id, name, window{...} }
│   ├── accounts [ { key, name, type, host, username, port, authMethod, socketType, identities[{..., smtpServerKey, htmlSigText, htmlSigFormat}] } ]
│   ├── smtp_servers [ { key, hostname, port, username, authMethod, socketType, description } ]
│   ├── folders  [ { account_key, root{...}, subFolders[...] } ]
│   ├── ui { tab_count, current_tab_mode, current_tab_title,
│   │        all_tabs[...], active_space, pane_layout{...}, selected_folder }
│   ├── preferences { ui_density, pane_config, default_sort_type, ... }
│   ├── addressbook { books[{ name, URI, contact_count }] }
│   └── compose { open_count, windows[...] }
├── raw: None
└── extra { probe_errors: [] }
```

## Namespace: `app`

| Field | Source | Type | Notes |
|---|---|---|---|
| `app.version` | `Services.appinfo.version` | str | e.g. "151.0" |
| `app.platform_version` | `Services.appinfo.platformVersion` | str | Gecko version |
| `app.build_id` | `Services.appinfo.appBuildID` | str | Build timestamp |
| `app.name` | `Services.appinfo.name` | str | "Thunderbird" |
| `app.window.width` | `mainWin.outerWidth` | int | px |
| `app.window.height` | `mainWin.outerHeight` | int | px |
| `app.window.x` | `mainWin.screenX` | int | screen coords |
| `app.window.y` | `mainWin.screenY` | int | screen coords |
| `app.window.fullscreen` | `sizemode == "fullscreen"` | bool | |
| `app.window.maximized` | `sizemode == "maximized"` | bool | |

## Namespace: `accounts`

List of configured mail/news/calendar accounts.

| Field | Source | Type | Notes |
|---|---|---|---|
| `accounts[i].key` | `account.key` | str | Unique account key, e.g. "account1" |
| `accounts[i].name` | `incomingServer.prettyName` | str | Display name |
| `accounts[i].type` | `incomingServer.type` | str | "imap", "pop3", "nntp", "none" |
| `accounts[i].host` | `incomingServer.hostName` | str | |
| `accounts[i].username` | `incomingServer.username` | str | |
| `accounts[i].port` | `incomingServer.port` | int | |
| `accounts[i].authMethod` | `incomingServer.authMethod` | int | 0=none, 3=plain, 4=CRAM-MD5, 5=NTLM, 10=OAuth2 |
| `accounts[i].socketType` | `incomingServer.socketType` | int | 0=plain, 2=STARTTLS, 3=SSL/TLS |
| `accounts[i].delete_model` | `incomingServer.deleteModel` | int/None | 0=move to trash, 1=mark deleted (IMAP), 2=delete immediately |
| `accounts[i].check_new_mail` | `mail.server.<key>.check_new_mail` | bool/None | Auto-check for new mail on this server |
| `accounts[i].spam_level` | `mail.server.<key>.spamLevel` | int/None | 0=disabled, 100=max spam filtering level |
| `accounts[i].move_on_spam` | `mail.server.<key>.moveOnSpam` | bool/None | Move spam to junk folder |
| `accounts[i].spam_action_target_folder` | `mail.server.<key>.spamActionTargetFolder` | str/None | Target folder URI for spam |
| `accounts[i].identities[j].email` | `identity.email` | str | |
| `accounts[i].identities[j].fullName` | `identity.fullName` | str | Display name for sender |
| `accounts[i].identities[j].replyTo` | `identity.replyTo` | str/None | |
| `accounts[i].identities[j].label` | `identity.label` | str/None | Account label |
| `accounts[i].identities[j].bccAddress` | `identity.doBccList` | str/None | Auto-BCC addr, null if disabled |
| `accounts[i].identities[j].smtpServerKey` | `identity.smtpServerKey` | str/None | SMTP server key (e.g. "smtp1"), null = default |
| `accounts[i].identities[j].htmlSigText` | `identity.htmlSigText` | str/None | HTML signature text content |
| `accounts[i].identities[j].htmlSigFormat` | `identity.htmlSigFormat` | bool | true if signature uses HTML format |
| `accounts[i].identities[j].replyOnTop` | `identity.replyOnTop` | int/None | 0=reply below quote, 1=reply above quote |
| `accounts[i].identities[j].autoQuote` | `identity.autoQuote` | bool/None | Auto-quote original message when replying |
| `accounts[i].identities[j].composeHtml` | `identity.composeHtml` | bool/None | Compose in HTML (true) or plain text (false) |
| `accounts[i].identities[j].sigBottom` | `identity.sigBottom` | bool/None | Signature below quoted text |
| `accounts[i].identities[j].sigOnReply` | `identity.sigOnReply` | bool/None | Include signature on reply |
| `accounts[i].identities[j].sigOnForward` | `identity.sigOnForward` | bool/None | Include signature on forward |

> Empty array on a fresh Thunderbird installation with no accounts configured.

## Namespace: `smtp_servers`

Configured outgoing (SMTP) mail servers.

| Field | Source | Type | Notes |
|---|---|---|---|
| `smtp_servers[i].key` | `server.key` | str | Unique key, e.g. "smtp1" |
| `smtp_servers[i].hostname` | `server.hostname` | str | e.g. "smtp.outlook.com" |
| `smtp_servers[i].port` | `server.port` | int | 0=default, 587=submission, 465=SMTPS |
| `smtp_servers[i].username` | `server.username` | str/None | |
| `smtp_servers[i].authMethod` | `server.authMethod` | int | 0=none, 3=plain, 4=CRAM-MD5, 5=NTLM, 10=OAuth2 |
| `smtp_servers[i].socketType` | `server.socketType` | int | 0=plain, 2=STARTTLS, 3=SSL/TLS |
| `smtp_servers[i].description` | `server.description` | str/None | |

## Namespace: `folders`

First-level folder hierarchy, up to 3 accounts.

| Field | Source | Type | Notes |
|---|---|---|---|
| `folders[i].account_key` | `account.key` | str | Links to `accounts[i].key` |
| `folders[i].root.name` | `rootFolder.name` | str | Typically account name |
| `folders[i].root.URI` | `rootFolder.URI` | str | |
| `folders[i].root.unread` | `rootFolder.getNumUnread(false)` | int | |
| `folders[i].root.total` | `rootFolder.getTotalMessages(false)` | int | |
| `folders[i].root.type_flags` | `rootFolder.flags` | int | Bitmask; 1=Inbox, 2=Drafts, 64=Sent, etc. |
| `folders[i].subFolders[j].*` | same as `root.*` | dict | Direct children only |

## Namespace: `ui`

Active tab, spaces toolbar, and 3-pane layout state.

| Field | Source | Type | Notes |
|---|---|---|---|
| `ui.tab_count` | `tabmail.tabInfo.length` | int | |
| `ui.current_tab_mode` | `tabmail.currentTabInfo.mode.name` | str/None | See tab modes below |
| `ui.current_tab_title` | `tabmail.currentTabInfo.title` | str/None | |
| `ui.all_tabs[i].index` | tab position | int | |
| `ui.all_tabs[i].mode` | `tab.mode.name` | str | |
| `ui.all_tabs[i].title` | `tab.title` | str/None | |
| `ui.all_tabs[i].selected` | `tab === currentTabInfo` | bool | |
| `ui.active_space` | spaces toolbar `aria-pressed`, tab spaceButtonId, or tab mode inference | str/None | e.g. "mail", "calendar", "addressBook", "tasks", "chat"; null for preferencesTab/contentTab |
| `ui.pane_layout.folder_pane_visible` | `#folderPane.hidden` | bool/None | null when not in mail3PaneTab |
| `ui.pane_layout.message_pane_visible` | `#messagePane.hidden` | bool/None | |
| `ui.pane_layout.thread_pane_visible` | `#threadPane.hidden` | bool/None | |
| `ui.selected_folder.name` | `about3pane.gFolder.name` | str/None | Folder shown in thread pane |
| `ui.selected_folder.URI` | `about3pane.gFolder.URI` | str/None | |

**Tab modes**: `mail3PaneTab`, `mailMessageTab`, `calendar`, `tasks`, `calendarEvent`,
`calendarTask`, `glodaFacet`, `contentTab`, `addressBookTab`, `preferencesTab`, `chat`

## Namespace: `preferences`

Key mail preferences from `Services.prefs`. These are live values.

| Field | Pref Key | Type | Notes |
|---|---|---|---|
| `preferences.ui_density` | `mail.uidensity` | int | 0=compact, 1=default, 2=relaxed |
| `preferences.pane_config` | `mail.pane_config.dynamic` | int | 1=classic, 2=wide (default), 3=vertical |
| `preferences.default_sort_type` | `mailnews.default_sort_type` | int | 18=date, 17=arrival, 1=sender, etc. |
| `preferences.default_sort_order` | `mailnews.default_sort_order` | int | 1=ascending, 2=descending |
| `preferences.default_view_flags` | `mailnews.default_view_flags` | int | 1=threaded, 0=flat |
| `preferences.spam_enabled` | `mail.spam.enabled` | bool/None | |
| `preferences.junk_threshold` | `mail.adaptivefilters.junk_threshold` | int/None | 0-100, default 90; lower = more aggressive |
| `preferences.disable_remote_image` | `mailnews.message_display.disable_remote_image` | bool/None | Block remote images in messages |
| `preferences.cookie_behavior` | `network.cookie.cookieBehavior` | int/None | 0=all, 1=same-origin, 2=none, 3=visited, 4=reject-tracker, 5=reject-cross-site |
| `preferences.thread_without_re` | `mail.thread_without_re` | bool | |
| `preferences.default_font_size` | `font.size.serif.x-western` | int/None | |
| `preferences.variable_width_font` | `font.name.serif.x-western` | str | Empty = system default |
| `preferences.fixed_width_font` | `font.name.monospace.x-western` | str | |
| `preferences.send_format` | `mail.default_send_format` | int | 0=auto, 1=plain, 2=html, 3=both |
| `preferences.plain_text_wrap_column` | `mailnews.wraplength` | int | default 72 |
| `preferences.check_new_mail` | `mail.startup.enabledMailCheckOnce` | bool/None | |
| `preferences.display_glyph` | `mail.display_glyph` | bool | Emoticons → images |
| `preferences.disable_format_flowed` | `mailnews.display.disable_format_flowed_support` | bool | |
| `preferences.do_not_track` | `privacy.donottrackheader.enabled` | bool | Send "Do Not Track" header |
| `preferences.compose_font_face` | `msgcompose.font_face` | str/None | Compose window font family, e.g. "Segoe UI" |
| `preferences.compose_font_size` | `msgcompose.font_size` | str/None | Compose window font size, e.g. "medium", "10pt" |

## Namespace: `addressbook`

| Field | Source | Type | Notes |
|---|---|---|---|
| `addressbook.books[i].name` | `directory.dirName` | str | |
| `addressbook.books[i].URI` | `directory.URI` | str | e.g. "jsaddrbook://abook.sqlite" |
| `addressbook.books[i].contact_count` | `directory.childCardCount` | int | |

Default books on a fresh install: "个人通讯录" (Personal), "Mac OS X 通讯录" (macOS only),
"集合通讯录" (Collected). On Ubuntu: "Personal Address Book", "Collected Addresses".

## Namespace: `compose`

State of open compose windows.

| Field | Source | Type | Notes |
|---|---|---|---|
| `compose.open_count` | count of `msgcompose` windows | int | 0 when no compose window open |
| `compose.windows[i].to` | `compFields.to` | str/None | Raw "To:" header value |
| `compose.windows[i].cc` | `compFields.cc` | str/None | |
| `compose.windows[i].bcc` | `compFields.bcc` | str/None | Blind carbon copy recipients |
| `compose.windows[i].subject` | `compFields.subject` | str/None | |
| `compose.windows[i].body_length` | `compFields.plainTextBody.length` | int/None | Length in chars |
| `compose.windows[i].is_html` | `compFields.useMultipartAlternative` | bool/None | HTML compose mode |
| `compose.windows[i].priority` | `compFields.priority` | int/None | 0=none, 1=highest, ..., 5=lowest |
| `compose.windows[i].attachments` | `attachmentBucket` children | list | `[{name: str, size: int}]` |
| `compose.windows[i].from_identity` | `gMsgCompose.identity` | dict/None | `{email: str, fullName: str, key: str}` — selected sender identity |
| `compose.windows[i].from_identity.email` | `identity.email` | str/None | e.g. "user@outlook.com" |
| `compose.windows[i].from_identity.fullName` | `identity.fullName` | str/None | Sender display name |
| `compose.windows[i].from_identity.key` | `identity.key` | str/None | Identity key e.g. "id2" |

## Common Task → Field Patterns

| Task type | Fields to check |
|---|---|
| Change display density | `preferences.ui_density` |
| Change pane layout | `preferences.pane_config` |
| Change sort order | `preferences.default_sort_type`, `preferences.default_sort_order` |
| Switch to calendar space | `ui.active_space == "calendar"` or `ui.current_tab_mode == "calendar"` |
| Open Preferences tab | `ui.current_tab_mode == "preferencesTab"` |
| Open address book | `ui.current_tab_mode == "addressBookTab"` or `ui.active_space == "addressBook"` |
| Configure account | `accounts[]` length change, or fields on the new account |
| Disable auto-check mail | `accounts[i].check_new_mail == false` for target account |
| Configure junk filter | `accounts[i].spam_level`, `accounts[i].move_on_spam`, `accounts[i].spam_action_target_folder` |
| Privacy: block remote content | `preferences.disable_remote_image == true` |
| Privacy: reject cookies | `preferences.cookie_behavior` (1=reject 3rd-party, 2=reject all) |
| Privacy: junk threshold | `preferences.junk_threshold` |
| Set delete behavior | `accounts[i].delete_model` (0=trash, 1=mark, 2=immediate) |
| Open compose window | `compose.open_count > 0` |
| Fill compose To field | `compose.windows[0].to` |
| Attach file to compose | `compose.windows[0].attachments` contains item with expected `name` |
| Save draft | `compose.windows[0].subject` set + Drafts folder total increased |
| Change wrap column | `preferences.plain_text_wrap_column` |
| Change default send format | `preferences.send_format` |
| Show/hide folder pane | `ui.pane_layout.folder_pane_visible` |
| Configure SMTP server | `smtp_servers[]` fields: hostname, port, authMethod, socketType, username |
| Set HTML signature | `accounts[i].identities[j].htmlSigText`, `.htmlSigFormat` |
| Compose with signature | `compose.open_count`, `compose.windows[0].is_html`, `compose.windows[0].body_length > 0` |

## Namespace: `tags`

Custom message tags (labels).

| Field | Source | Type | Notes |
|---|---|---|---|
| `tags[i].key` | `mailnews.tags.<key>` | str | Tag key, e.g. "$label1" |
| `tags[i].tag` | `mailnews.tags.<key>.tag` | str | Display name, e.g. "Important" |
| `tags[i].color` | `mailnews.tags.<key>.color` | str | Hex color, e.g. "#FF0000" |
| `tags[i].ordinal` | `mailnews.tags.<key>.ordinal` | str | Sort order |

### Common Task Patterns — Tags

| Task | Verifier checks |
|---|---|
| Create custom tag | `tags` contains item with expected `tag` name and `color` |
| Rename/recolor tag | `tags[i].tag` or `tags[i].color` matches new value |
| Delete tag | `tags` no longer contains item with given `key` |

## Namespace: `filters`

List of message filter rules per account.

| Field | Source | Type | Notes |
|---|---|---|---|
| `filters[i].account_key` | account key | str | e.g. "account1" |
| `filters[i].server` | server hostname | str | |
| `filters[i].count` | filter count | int | |
| `filters[i].items[j].name` | `filter.filterName` | str | Filter display name |
| `filters[i].items[j].enabled` | `filter.enabled` | bool | |
| `filters[i].items[j].type` | `filter.filterType` | int | 1=incoming, 2=manual, etc. |
| `filters[i].items[j].applyToSubfolders` | | bool | |
| `filters[i].items[j].terms[k].attrib` | search term attribute | str | e.g. "sender", "subject" |
| `filters[i].items[j].terms[k].op` | search operator | int | |
| `filters[i].items[j].terms[k].value` | match value | str | |
| `filters[i].items[j].actions[k].type` | action type | int | |
| `filters[i].items[j].actions[k].target` | target folder/value | str/null | |

### Common Task Patterns — Filters

| Task | Verifier checks |
|---|---|
| Create message filter | `filters[i].items` length increased, new item has expected `name` and `terms` |
| Enable/disable filter | `filters[i].items[j].enabled` matches expected value |
| Delete filter | `filters[i].items` no longer contains item with given `name` |

## Filesystem namespace (auto-injected by pipeline)

The synthesis pipeline automatically probes file paths mentioned in the task
instruction and injects a `filesystem` namespace into the state dict. This is
NOT part of the Thunderbird adapter itself — it is added by `_generic_live.py`
after each snapshot.

| Field | Type | Description |
|-------|------|-------------|
| `filesystem.files[]` | list | One entry per path extracted from instruction |
| `filesystem.files[].path` | str | Original canonical path (e.g. `/home/user/emails.bak/msg.eml`) |
| `filesystem.files[].exists` | bool | Whether the file exists on disk |
| `filesystem.files[].size` | int | File size in bytes (0 if missing) |
| `filesystem.files[].non_empty` | bool | `size > 0` |

**Verifier example** for file-export tasks:

```python
def cp_exported_file_exists(state: dict) -> Reason:
    for f in state.get("filesystem", {}).get("files", []):
        if f["path"].endswith(".eml") or f["path"].endswith(".xlsx"):
            if f["exists"] and f["non_empty"]:
                return Reason(True, f"export file exists ({f['size']} bytes)")
            return Reason(False, f"export file missing or empty at {f['path']}")
    return Reason(False, "no export path found in filesystem probe")
```

This namespace is available for **all software**, not just Thunderbird.

---

## Namespace: `view_state`

Live per-tab view state from the current mail 3-pane tab. Only populated when
`ui.current_tab_mode == "mail3PaneTab"`.

| Field | Source | Type | Notes |
|---|---|---|---|
| `view_state.sort_type` | `gDBView.sortType` | int/None | Live per-folder sort type (may differ from `preferences.default_sort_type`) |
| `view_state.sort_order` | `gDBView.sortOrder` | int/None | 1=ascending, 2=descending |
| `view_state.row_count` | `gDBView.rowCount` | int/None | Number of visible rows in thread pane |
| `view_state.selected_count` | `selection.count` | int | Number of selected messages |
| `view_state.selected_message.subject` | `hdr.mime2DecodedSubject` | str/None | First selected message subject |
| `view_state.selected_message.messageId` | `hdr.messageId` | str/None | Message-ID header |
| `view_state.selected_message.author` | `hdr.mime2DecodedAuthor` | str/None | From header |
| `view_state.quick_filter.visible` | `filterer.visible` | bool/None | Quick filter bar shown |
| `view_state.quick_filter.text` | `filterValues.text.text` | str/None | Text filter value |
| `view_state.quick_filter.unread` | `filterValues.unread` | bool/None | Unread filter toggle |
| `view_state.quick_filter.starred` | `filterValues.starred` | bool/None | Starred filter toggle |
| `view_state.quick_filter.attachment` | `filterValues.attachment` | bool/None | Has-attachment filter toggle |
| `view_state.folder_view_modes` | `folderPane.activeModes` | list/None | e.g. `["all"]`, `["smart"]` (Unified/Smart Folders), `["favorite"]` |
| `view_state.columns` | `threadPane.columns` | list/None | Column config: `[{id, hidden, ordinal}]` |

### Common Task Patterns — View State

| Task | Verifier checks |
|---|---|
| Enable Unified Inbox / Smart Folders | `view_state.folder_view_modes` includes `"smart"` |
| Filter by unread | `view_state.quick_filter.unread == true` |
| Change per-folder sort | `view_state.sort_type` and `view_state.sort_order` |

---

## What is NOT Captured

- **Message content / headers** of individual messages (no database query)
- **Thread/message selection** (gDBView row index — not exposed in probe for perf reasons)
- **Folder message list** (too many rows to include in every snapshot)
- **Per-folder sort/view settings** (stored in msf files, not via IPC)
- **Calendar events** (CalDAV / ICS data requires separate calendar API)
- **Chat state** (connected accounts, messages)
- ~~Filter rules~~ — **now captured** in `state.filters[]` (see Namespace: filters below)
- **Extension/addon state** (extensions run in a separate host context)
- **Status bar contents** (currently not queried)
- **Column configuration** in thread pane (stored in per-folder XUL state)

## How to Extend

To add new preference keys, append to the `ret.preferences = { ... }` block in
`_PROBE_JS` in `adapter.py` and add a row to this catalog.

To add folder sub-levels (beyond first level), increase the depth limit in the
folder traversal loop in `_PROBE_JS`.

To expose message-level state, add a query using `gDBView` or `MailUtils.displayMessage`
inside the inner window context (via `cur.chromeBrowser.contentWindow`).
