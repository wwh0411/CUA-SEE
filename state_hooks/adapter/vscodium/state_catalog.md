# VSCodium / VS Code State Catalog

VS Code (and its FOSS rebuild VSCodium) is an Electron app whose renderer
process speaks the Chrome DevTools Protocol when launched with

```
code   --remote-debugging-port=9223
codium --remote-debugging-port=9223
```

We attach to the renderer and run one `Runtime.evaluate` per snapshot that
scrapes the workbench DOM plus `vscode.process.env`. The DOM hooks we rely on
have been stable across VS Code 1.70+.

We intentionally do **not** rely on `vscode://` URIs, a helper extension, or
any proposed API — the DOM probe works on a stock install with no
configuration beyond the debug flag.

---

## Snapshot shape

```
CanonicalState
├── meta
│   ├── software        : "vscodium" (override with variant=)
│   ├── window_title    : document.title
│   ├── filename        : active tab's full path (or None)
│   └── modified        : active tab.dirty
├── state
│   ├── workspace       : { name, root, title, trusted }
│   ├── editors         : { tabs[], active, language, encoding, eol,
│   │                       indentation, cursor{}, breadcrumbs[] }
│   ├── sidebar         : { active_view, panels[] }
│   ├── terminals       : { count }
│   ├── git             : { branch }
│   ├── problems        : { text, errors, warnings }
│   └── statusbar       : { <id>: <text> }
├── raw  : null
└── extra
    └── probe_errors : [str]
```

---

## `state.workspace`

| Field     | Source                                                          | Notes |
|-----------|-----------------------------------------------------------------|-------|
| `name`    | First `.part.sidebar .pane .pane-header .title` text; fallback: parsed from `document.title` | Root folder / workspace name |
| `root`    | `vscode.process.env.VSCODE_CWD`                                 | Absolute path of the workspace root directory |
| `title`   | `document.title`                                                | Full window title |
| `trusted` | `#status.workspaceTrust` absence/text                           | `True` when trusted, `False` in Restricted Mode, `None` if unknown |

VS Code on macOS uses em-dash `—` as separator; Linux/Windows use ` - `.

---

## `state.editors`

### `tabs[i]`

| Field    | DOM source                                                     | Notes |
|----------|----------------------------------------------------------------|-------|
| `name`   | `.tab-label` text content                                      | Short filename (e.g. `adapter.py`) |
| `path`   | `.tab-label[aria-label]` when it differs from the name        | Full path, e.g. `~/PythonProject/OS-Gym/state_hooks/vscodium/adapter.py`. `null` for special tabs (Welcome, Settings). |
| `dirty`  | `.tab.classList.contains('dirty')`                             | Unsaved changes marker |
| `pinned` | `.tab.classList.contains('pinned')`                            | |
| `active` | `.tab.classList.contains('active')`                            | Foreground editor |

`active` is the first tab where `active === true`. Multi-group splits are
flattened.

> **Key change vs. old adapter:** `path` is now read from the tab-label's
> `aria-label` attribute rather than the deprecated `title` attribute on the
> `.tab` element, which modern VS Code leaves empty.

### Active-editor convenience fields

These are `null` when no file editor is focused (Welcome tab, Settings, etc.).

| Field         | DOM source                              | Notes |
|---------------|-----------------------------------------|-------|
| `language`    | `#status.editor.mode` text              | e.g. `"Python"`, `"TypeScript"` |
| `encoding`    | `#status.editor.encoding` text          | e.g. `"UTF-8"` |
| `eol`         | `#status.editor.eol` text               | `"LF"` or `"CRLF"` |
| `indentation` | `#status.editor.indentation` text       | e.g. `"Spaces: 2"`, `"Tab Size: 4"` |

### `editors.cursor`

| Field            | Parsed from                          | Notes |
|------------------|--------------------------------------|-------|
| `raw`            | `#status.editor.selection` text      | e.g. `"Ln 5, Col 3"` or `"Ln 5, Col 3 (12 selected)"` |
| `line`           | regex on `raw`                       | 1-based current line number |
| `col`            | regex on `raw`                       | 1-based current column |
| `chars_selected` | regex on `raw`                       | characters in selection, or `null` |
| `lines_selected` | regex on `raw`                       | lines in selection, or `null` |

### `editors.breadcrumbs`

List of path segment strings from `.monaco-breadcrumb-item` elements.
Example: `["state_hooks", "vscodium", "adapter.py"]`.

---

## `state.sidebar`

| Field          | DOM source                                                          | Notes |
|----------------|----------------------------------------------------------------------|-------|
| `active_view`  | `.activitybar .action-item.checked a.action-label[aria-label]`      | Short name: `"Explorer"`, `"Search"`, `"Source Control"`, `"Run and Debug"`, `"Extensions"` |
| `panels`       | `.part.sidebar .pane` headers                                        | List of `{name, expanded}` dicts showing all sidebar panels |

> **Key change vs. old adapter:** The inner `<a>` element's `aria-label` is
> used instead of the outer `<li>` because VS Code 1.80+ stopped setting the
> aria-label on the list item.

---

## `state.terminals`

| Field   | DOM source                                                              | Notes |
|---------|-------------------------------------------------------------------------|-------|
| `count` | `document.querySelectorAll('.terminal-wrapper').length` with `.xterm` fallback | One terminal-wrapper per terminal instance |

---

## `state.git`

| Field    | DOM source                                   | Notes |
|----------|----------------------------------------------|-------|
| `branch` | `#status.scm` text (stripped of icon chars) | `null` when the workspace is untrusted (Restricted Mode) or no git repo is detected |

---

## `state.problems`

| Field      | DOM source                                   | Notes |
|------------|----------------------------------------------|-------|
| `text`     | `#status.problems` text content              | e.g. `"0  0"` |
| `errors`   | first number in `text`                       | integer error count |
| `warnings` | second number in `text`                      | integer warning count |

---

## `state.statusbar`

A flat dict keyed by the status-bar item's DOM `id` (or `aria-label` fallback)
with the visible text as value. Common keys when a text file is open:

| Key                        | Typical value          |
|----------------------------|------------------------|
| `status.scm`               | current git branch     |
| `status.editor.selection`  | `"Ln 5, Col 3"`        |
| `status.editor.mode`       | `"Python"`             |
| `status.editor.encoding`   | `"UTF-8"`              |
| `status.editor.eol`        | `"LF"`                 |
| `status.editor.indentation`| `"Spaces: 2"`          |
| `status.problems`          | `"0  0"`               |
| `status.workspaceTrust`    | `"Restricted Mode"`    |
| `chat.statusBarEntry`      | (Copilot/chat icon)    |

---

## Task patterns → fields

| Task type                                | Fields to check |
|------------------------------------------|-----------------|
| "open file X"                            | `editors.tabs[].name`, `.active` |
| "X is the active tab"                    | `editors.active.name` |
| "X has unsaved changes"                  | `editors.tabs[].dirty` |
| "open the integrated terminal"           | `terminals.count >= 1` |
| "open the Source Control view"           | `sidebar.active_view == "Source Control"` |
| "open workspace Y"                       | `workspace.name == "Y"` |
| "current git branch is X"               | `git.branch == "X"` |
| "cursor is at line N"                    | `editors.cursor.line == N` |
| "file uses UTF-8 encoding"               | `editors.encoding == "UTF-8"` |
| "file uses LF line endings"              | `editors.eol == "LF"` |
| "no errors in workspace"                 | `problems.errors == 0` |
| "file path contains /foo/bar"            | `editors.active.path` |
| "workspace root is /path/to/project"     | `workspace.root` |

---

## What is NOT captured

- **Extension list** — VS Code's extensions API is only accessible from
  within a VS Code extension; the DOM does not expose the installed list.
- **File content** — Would require a separate `Runtime.evaluate` over `fetch()`
  or `vscode.ipcRenderer.invoke()`; add a dedicated probe if a task needs it.
- **Git diff / staged files** — The SCM panel contents are not in the DOM
  reliably without opening the Source Control view.
- **Debug breakpoints / call stack** — Available in the debug panel DOM but
  not included in the default probe; extend `_PROBE_JS` if needed.
- **Output / Debug Console panel text** — Available but large; add a targeted
  probe if needed.
- **App version** — Not exposed in the renderer process environment in a
  reliable way; can be read from the app's `package.json` on disk.

## How to extend

Add fields by extending `_PROBE_JS` in `adapter.py`. Each new field should
go in a `_safe('name', function(){...}, default)` block so a DOM-shape
change doesn't sink the whole snapshot — the failure ends up in
`extra.probe_errors`.
