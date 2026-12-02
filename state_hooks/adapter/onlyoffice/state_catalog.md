# OnlyOffice Desktop — State Catalog

## Runtime & Transport

**Runtime**: OnlyOffice Desktop embeds Chromium via CEF (Chromium Embedded Framework).  
**Transport**: Chrome DevTools Protocol (CDP) — `core/transports/cdp.CDPClient` on port 9226.

Launch with:
```
open -a ONLYOFFICE --args --remote-debugging-port=9226 --remote-allow-origins='*'
# Linux:
$ONLYOFFICE_BIN --remote-debugging-port=9226 --remote-allow-origins='*'
```

### Page architecture

OnlyOffice Desktop runs multiple CDP page targets simultaneously:

| Target URL pattern | Purpose |
|---|---|
| `.../login/index.html` | Home screen — always present |
| `.../editors/.../index.html?doctype=word&title=...` | Word processor tab |
| `.../editors/.../index.html?doctype=cell&title=...` | Spreadsheet tab |
| `.../editors/.../index.html?doctype=slide&title=...` | Presentation tab |
| `.../editors/.../index.html?doctype=pdf&title=...` | PDF viewer tab |

The adapter:
1. Always connects to the home screen page for `app` state and `recent_files`.
2. If any editor tab is open, additionally connects to the first editor tab for
   `document` and `editor` state.

### JS probe globals

| Global | Location | Notes |
|---|---|---|
| `window.AscDesktopEditor` | Both home & editor pages | Desktop bridge |
| `window.app.controller.recent.check_list` | Home page only | Recent files dict |
| `window.editor` | `frameEditor` iframe inside editor page | Editor API instance (word/PDF; may be undefined for spreadsheets) |
| `window.DocsAPI` | Editor page outer frame | Low-level doc API |
| `window.Asc` / `window.AscCommon` | `frameEditor` iframe | SDK namespaces |

---

## Snapshot shape

```
CanonicalState
├── software         "onlyoffice"
├── meta
│   ├── software     "onlyoffice"
│   ├── app_version  engine_version as string
│   ├── window_title title of the home screen window
│   ├── filename     URL-param title of the active editor doc (or None)
│   └── modified     True when open_changes_count > 0 (or None)
├── state
│   ├── app          Application-level capabilities and file state
│   ├── document     Document metadata from URL params and editor object
│   ├── editor       Document editing state (undo/redo/track-changes/etc.)
│   ├── tabs         List of all CDP page tabs
│   └── recent_files List of recently-opened local file paths
├── raw              None (no synchronous save-serializer surface)
└── extra
    ├── probe_errors  List of JS errors caught during probing
    └── port          CDP port number
```

---

## Namespace: `app`

| Field | Source | Type | Notes |
|---|---|---|---|
| `engine_version` | `AscDesktopEditor.getEngineVersion()` | int | Chromium engine version (e.g. 109) |
| `support_macroses` | `AscDesktopEditor.isSupportMacroses()` | bool | Whether macro execution is enabled |
| `support_plugins` | `AscDesktopEditor.isSupportPlugins()` | bool | Whether plugin system is enabled |
| `crypto_mode` | `AscDesktopEditor.GetCryptoMode()` | int | 0 = no encryption, non-zero = encrypted mode |
| `is_local_file` | `AscDesktopEditor.IsLocalFile()` | bool\|None | True when editing a local (not cloud) file |
| `is_read_only` | `AscDesktopEditor.IsNativeViewer()` | bool | True when opened in viewer mode (not editor) |
| `is_local_file_saved` | `AscDesktopEditor.LocalFileGetSaved()` | bool\|None | Whether the current local file has been saved |
| `local_file_path` | `AscDesktopEditor.LocalFileGetSourcePath()` | str\|None | Absolute path of the open local file (empty string → mapped to None) |
| `open_changes_count` | `AscDesktopEditor.LocalFileGetOpenChangesCount()` | int | Number of unsaved changes tracked since open |
| `current_changes_index` | `AscDesktopEditor.LocalFileGetCurrentChangesIndex()` | int | Index into changes stack |

**Notes**:
- `is_local_file`, `is_read_only`, `is_local_file_saved`, `local_file_path`,
  `open_changes_count`, `current_changes_index` are `None` when no editor tab is open.
- `local_file_path` returns `None` even when a local file is open for some file types
  (the AscDesktopEditor API returns an empty string in those cases).

---

## Namespace: `document`

Populated from the editor tab's URL parameters and `window.editor` object.
All fields are `None` when no editor tab is open.

| Field | Source | Type | Notes |
|---|---|---|---|
| `doctype` | URL param `?doctype=` | str\|None | `"word"`, `"cell"`, `"slide"`, `"pdf"` |
| `doctype_name` | derived | str | Human-readable: `"writer"`, `"spreadsheet"`, `"presentation"`, `"pdf"` |
| `title` | URL param `?title=` | str\|None | Filename with extension (e.g. `"report.docx"`) |
| `lang` | URL param `?lang=` | str\|None | UI language code (e.g. `"zh-ZH"`, `"en-US"`) |
| `username` | URL param `?username=` | str\|None | Author name shown in the editor |
| `ui_theme` | URL param `?uitheme=` | str\|None | UI color theme (e.g. `"theme-system"`, `"theme-dark"`) |
| `doc_name` | `editor.asc_getDocumentName()` | str\|None | Same as `title` but from JS API; None if editor not loaded |
| `doc_type_code` | `editor.DocumentType` | int\|None | Internal type code: 2=word, 3=cell, 4=slide |
| `frame_title` | `frameEditor.document.title` | str\|None | `"<filename> - ONLYOFFICE"` |
| `sections_count` | `editor.asc_GetSectionsCount()` | int\|None | Number of sections (word only) |
| `is_compat_mode` | `editor.asc_isCompatibilityMode()` | bool\|None | Whether file was opened in compatibility mode |

---

## Namespace: `editor`

Live editing state from `window.editor` inside the `frameEditor` iframe.
All fields default to `False`/`0`/`""` when no editor object is available.

| Field | Source | Type | Notes |
|---|---|---|---|
| `can_undo` | `editor.asc_getCanUndo()` | bool | Whether undo is available |
| `can_redo` | `editor.asc_getCanRedo()` | bool | Whether redo is available |
| `can_save` | `editor.asc_isDocumentCanSave()` | bool | Whether save action would do anything |
| `track_revisions` | `editor.asc_IsTrackRevisions()` | bool | Whether track-changes is enabled |
| `display_mode_review` | `editor.asc_GetDisplayModeInReview()` | int | Review display mode: 0=show markup, 1=final, 2=original |
| `view_rulers` | `editor.asc_GetViewRulers()` | bool\|None | Whether ruler is visible |
| `selected_text` | `editor.asc_GetSelectedText()` | str | Currently selected text (empty string = no selection) |
| `locale` | `editor.asc_getLocale()` | str\|None | Document locale (e.g. `"zh-ZH"`) |
| `is_offline` | `editor.asc_isOffline()` | bool\|None | Whether running in offline/local mode |
| `is_final` | `editor.asc_isFinal()` | bool | Whether document is marked as final |
| `is_rtl` | `editor.asc_isRtlTextDirection()` | bool | Whether RTL text direction is active |
| `is_available` | derived | bool | True when `window.editor` is loaded and `doc_name` is present |

---

## Namespace: `tabs`

List of all CDP page targets of type `page`.

| Field | Source | Type | Notes |
|---|---|---|---|
| `id` | CDP `/json` `id` | str | CDP target ID |
| `title` | CDP `/json` `title` | str | Window title of this page |
| `url` | CDP `/json` `url` | str | Full URL of the page |
| `doctype` | parsed from `url` | str\|None | `"word"`, `"cell"`, `"slide"`, `"pdf"` or None |
| `doc_title` | parsed from `url` | str\|None | Document filename from URL `?title=` |
| `is_editor` | derived | bool | True when this tab is an editor (not home screen) |

---

## Namespace: `recent_files`

List of recently-opened local files, from `app.controller.recent.check_list`.
Only populated from the home screen page.

| Field | Source | Type | Notes |
|---|---|---|---|
| `path` | `check_list` value | str | Absolute file path |
| `name` | derived | str | Filename with extension |
| `ext` | derived | str | Lowercase file extension |

---

## Patterns — mapping task categories to fields

| Task | Fields to check |
|---|---|
| Open a specific document | `document.title` or `document.doc_name` |
| Check document type | `document.doctype` or `document.doctype_name` |
| Enable track changes | `editor.track_revisions` == True |
| Check modified state | `meta.modified` or `app.open_changes_count > 0` |
| Check saved state | `app.is_local_file_saved` |
| Read-only / viewer mode | `app.is_read_only` |
| Count open editor tabs | `len([t for t in tabs if t["is_editor"]])` |
| Check recent files | `recent_files[*].path` or `recent_files[*].name` |
| Check review mode | `editor.display_mode_review` |
| Check ruler visible | `editor.view_rulers` |
| Mark document as final | `editor.is_final` |

---

## What is NOT captured

- **Zoom level**: OnlyOffice does not expose current zoom percentage via CDP JS API.
- **Cursor/caret position**: Exact cursor location within document content is not accessible without writing a plugin.
- **Sheet names / active sheet**: Spreadsheet sheet names and active sheet index require the editor's `window.editor` to be fully loaded; the adapter exposes the framework but `doc_type_code==3` (cell) cases may have `editor.is_available==False` when the file has issues.
- **Slide count / active slide**: Presentation-specific state (slide count, current slide) is not exposed; `doc_type_code==4` indicates a presentation.
- **Comments**: Comment list/count is not included (async callback-based API).
- **Spell-check state**: Spell-check results are push-based (callbacks), not poll-based.
- **Plugin state**: Currently active/open plugins are not enumerated.
- **Clipboard contents**: Not accessible via CDP JS.
- **Actual file content**: No synchronous in-memory save serializer is available via the JS bridge without writing to disk.
- **Undo history details**: Only `can_undo`/`can_redo` booleans are exposed; the actual change history is not.

---

## How to extend

To add new fields from `window.editor`:
1. Find the method name in `_editor_probe.js` section by searching `Object.getPropertyNames()` on the prototype chain for `asc_` prefixes.
2. Add the call inside `_EDITOR_PROBE_JS` using `_safe('name', function(){ return ed.asc_NewMethod(); }, default)`.
3. Map the result into `state["editor"]` or `state["document"]` in `adapter.py`'s `snapshot()`.
4. Document the field in this catalog.

To add new fields from `window.AscDesktopEditor`:
1. Add inside `_HOME_PROBE_JS` (for home-screen data) or `_EDITOR_PROBE_JS` (for per-doc data).
2. Avoid methods that cause crashes: `getDocumentInfo()`, `GetOpenedFile()`, `setDocumentInfo()` — these crash the CEF renderer process.
