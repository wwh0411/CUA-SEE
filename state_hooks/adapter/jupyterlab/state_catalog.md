# JupyterLab State Catalog

JupyterLab is a browser frontend on top of the Jupyter Server. The
authoritative state lives on the server, exposed by a documented REST API
mounted by upstream `jupyter_server` (status / contents / sessions /
kernels / terminals / kernelspecs) plus JupyterLab's own workspace endpoint
mounted by `labapp.py` (workspaces).

The adapter talks to that REST API directly. We deliberately do **not**
attach via CDP to Chrome — the server endpoints are stable across both
JupyterLab 3.x and 4.x and require no browser to be open.

Launch the server with `--ServerApp.token=''` for tokenless access, or pass
the token to `JupyterLabAdapter(token=...)`.

---

## Snapshot shape

```
CanonicalState
├── meta
│   ├── software : "jupyterlab"
│   ├── app_version : str         from /api/status `version`
│   ├── window_title : null
│   └── filename : null
├── state
│   ├── server      : { version, started, last_activity, connections, ... }
│   ├── contents    : { path, type, entries[...] }      root directory listing
│   ├── notebooks   : { <path>: { cells[...], cell_count, nbformat, ... } }  per-cell content
│   ├── sessions    : [ { id, path, type, kernel_id, kernel_name, ... } ]
│   ├── kernels     : [ { id, name, execution_state, ... } ]
│   ├── terminals   : [ { name, last_activity } ]
│   ├── kernelspecs : { names: [...], default: str }
│   └── workspaces  : { <name>: <ws_doc>, ... }
├── raw  : null                                no single canonical save
└── extra
    ├── base_url : str
    └── probe_errors : [str]                   per-endpoint failures
```

`raw` is intentionally `None`. Saved workspace files (.jupyterlab-workspace)
are themselves JSON documents already in `state.workspaces`; per-notebook
cell content is pulled into `state.notebooks` by default (set
`read_notebooks=False` to skip).

## `state.server`

| Field          | Source                              | Notes |
|----------------|-------------------------------------|-------|
| `version`      | `/api/status.version`              | Jupyter Server version |
| `started`      | `/api/status.started`              | ISO timestamp |
| `last_activity`| `/api/status.last_activity`        | ISO timestamp |
| `connections`  | `/api/status.connections`          | total live WebSocket connections |
| `kernels_count`| `/api/status.kernels`              | int |
| `url`          | adapter `base_url`                 | constant |

## `state.contents`

`/api/contents` with `content=1` returns the listing of the root directory
the server was started in. Each entry:

| Field           | Source                                  | Notes |
|-----------------|------------------------------------------|-------|
| `name`          | `entries[].name`                        | basename |
| `path`          | `entries[].path`                        | relative to server root |
| `type`          | `entries[].type`                        | `directory`/`notebook`/`file` |
| `size`          | `entries[].size`                        | bytes (notebooks: null) |
| `last_modified` | `entries[].last_modified`               | ISO |
| `mimetype`      | `entries[].mimetype`                    | nullable |

## `state.notebooks`

Per-notebook document model, keyed by server-relative path. Paths come from
the root listing (`type=="notebook"`) plus any `.ipynb` in `state.sessions`.
Each notebook is fetched via `/api/contents/<path>?content=1`. Image blobs in
outputs are dropped; text/errors are kept.

| Field          | Source                                  | Notes |
|----------------|------------------------------------------|-------|
| `path`         | `content.path`                          | server-relative |
| `name`         | `content.name`                          | basename |
| `last_modified`| `content.last_modified`                 | ISO |
| `nbformat`     | `content.content.nbformat`              | int |
| `kernelspec`   | `content...metadata.kernelspec.name`    | e.g. `python3` |
| `language`     | `content...metadata.language_info.name` | e.g. `python` |
| `cell_count`   | `len(cells)`                            | full count (before cap) |
| `cells`        | `cells[:max_cells]`                     | see below |

Each cell:

| Field             | Source                  | Notes |
|-------------------|-------------------------|-------|
| `cell_type`       | `cell.cell_type`        | `code`/`markdown`/`raw` |
| `source`          | `cell.source`           | joined to one string |
| `execution_count` | `cell.execution_count`  | null if never run; run-order otherwise |
| `tags`            | `cell.metadata.tags`    | list of string tags (e.g. `["model-config"]`) |
| `outputs`         | `cell.outputs` (code)   | list of compact output summaries |

Each output summary: `output_type` plus — for `stream`: `name`,`text`; for
`execute_result`/`display_data`: `mime_types`,`text_plain`; for `error`:
`ename`,`evalue`.

Caps: `max_notebooks` (default 20) notebooks, `max_cells` (default 200)
cells each.

## `state.sessions`

Each session pairs a path (the open notebook/file) with the kernel running it.

| Field          | Source                       | Notes |
|----------------|------------------------------|-------|
| `id`           | `session.id`                 | |
| `name`         | `session.name`               | usually basename |
| `path`         | `session.path`               | server-relative path |
| `type`         | `session.type`               | `notebook` or `console` |
| `kernel_id`    | `session.kernel.id`          | |
| `kernel_name`  | `session.kernel.name`        | e.g. `python3` |
| `kernel_state` | `session.kernel.execution_state` | `idle`/`busy`/`starting` |

## `state.kernels`

| Field            | Source                       | Notes |
|------------------|------------------------------|-------|
| `id`             | `kernel.id`                  | |
| `name`           | `kernel.name`                | matches a kernelspec |
| `execution_state`| `kernel.execution_state`    | `idle`/`busy`/`starting`/`dead` |
| `connections`    | `kernel.connections`        | client count |
| `last_activity`  | `kernel.last_activity`      | ISO |

## `state.terminals`

| Field          | Source                  | Notes |
|----------------|-------------------------|-------|
| `name`         | `terminal.name`         | `1`, `2`, … |
| `last_activity`| `terminal.last_activity`| |

## `state.kernelspecs`

| Field      | Source                                         | Notes |
|------------|-------------------------------------------------|-------|
| `names`    | keys of `/api/kernelspecs.kernelspecs`         | available interpreter specs |
| `default`  | `/api/kernelspecs.default`                     | string (often `python3`) |

## `state.workspaces`

Map of workspace-name → workspace-doc, fetched from
`/api/workspaces/<name>`. The doc shape JupyterLab uses today:

```
{
  "data": { "<plugin-id>:<key>": <state>, ... },
  "metadata": { "id": "<name>", "last_modified": "...", ... }
}
```

By default we fetch the `default` workspace plus any `.jupyterlab-workspace`
file found in the root content listing. Pass `workspace_names=[...]` to the
adapter to force a list.

---

## Task patterns → fields

| Task type                                              | Fields |
|--------------------------------------------------------|--------|
| "open notebook X"                                      | `sessions[].path` (basename match), `sessions[].kernel_id` |
| "start a Python kernel"                                | `kernels[].name`, `kernels[].execution_state` |
| "open a terminal"                                      | `terminals[]` (length ≥ 1) |
| "save workspace as Y"                                  | `workspaces[Y]` exists; payload `data` or `metadata` |
| "verify file Z is in the working directory"            | `contents.entries[].name` |
| "switch kernel to spec X"                              | `sessions[].kernel_name == "X"` |
| "verify the kernel is idle (no run in progress)"       | `kernels[].execution_state == "idle"` |
| "JupyterLab is reachable"                              | `meta.app_version is not None` |
| "add a cell tag / tag a cell"                          | `notebooks[p].cells[].tags` (list contains tag name) |
| "add a cell that does X / edit cell source"            | `notebooks[p].cells[].source` |
| "run all cells / cell N was executed"                  | `notebooks[p].cells[].execution_count` |
| "the notebook output equals/contains X"                | `notebooks[p].cells[].outputs[].text*` |
| "no cell raised an error"                              | no `outputs[].output_type == "error"` |
| "notebook has N cells"                                 | `notebooks[p].cell_count` |

---

## What is NOT captured

- **Live (unsaved) cell edits in the browser.** `state.notebooks` reflects
  the notebook JSON *on disk* (the server's contents API). Edits typed into
  the Lab UI but not yet saved aren't visible until the autosave/save fires.
  For unsaved UI state, attach via CDP.
- **Image / rich-media output blobs.** Output summaries keep `mime_types`
  and `text/plain` but drop base64 image/HTML payloads to keep snapshots
  small. Add them in `_summarize_output` if a task needs to assert on a
  rendered image.
- **Active tab / focused widget in the lab UI.** That lives in the
  browser's JS state. To check it, attach via CDP on a separate adapter or
  add a `@jupyterlab/application` extension that mirrors `app.shell` into
  a server-side handler.
- **Open dialogs / context-menu state.** UI-only.
- **Cell execution counter for a specific cell.** Same reason — cell state
  is in the notebook JSON or in the kernel; the adapter sees the kernel's
  aggregate state, not per-cell counters.
- **Extension activation status.** Available at
  `/lab/api/listings/...` but skipped to keep snapshots fast; add a probe
  if needed.

## How to extend

Add a property to `state` by:
1. extending `JupyterLabAdapter.snapshot()` with the new API call wrapped
   in the local `_safe()` so a failure doesn't sink the rest;
2. adding a row to this catalog.

The transport is generic (`core/transports/http_json.py`) — any other API
endpoint is a one-liner.
