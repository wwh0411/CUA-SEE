# drawio State Catalog

This file documents every field the drawio adapter exposes in `CanonicalState`.
It is the contract evaluators rely on. When you add a new field to `adapter.py`
or `parser.py`, update the corresponding row here.

The catalog has two purposes:
1. **Discovery** — for someone writing a new evaluator: "can I tell whether X happened?"
2. **Task ↔ state mapping** — see `Task Patterns` near the bottom for which
   fields each common task type relies on.

---

## Snapshot shape

```
CanonicalState
├── schema_version : int           always 1 for now
├── software       : "drawio"
├── captured_at    : float         unix seconds at snapshot time
├── meta           : Meta          app / window / file metadata
├── raw            : Raw | None    canonical mxfile XML
├── state          : dict          structured view, namespaces below
└── extra          : dict          probe_errors and future debug info
```

---

## `meta` — app & file identity

| Field                  | Type      | Source (JS)                                   | Notes |
|------------------------|-----------|-----------------------------------------------|-------|
| `meta.software`        | `"drawio"`| constant                                      | adapter id |
| `meta.app_version`     | str/null  | `EditorUi.VERSION`                            | drawio build version |
| `meta.window_title`    | str/null  | `document.title`                              | reflects filename + dirty marker |
| `meta.filename`        | str/null  | `getCurrentFile().getTitle()`                 | null if untitled |
| `meta.modified`        | bool/null | `currentFile.isModified()` / `currentFile.modified`, falling back to `editor.modified` when no file is loaded | drawio-desktop only resets the **file**'s modified flag on save, not the editor's; the title-bar `*` follows the file flag, so this field matches what the user sees |

---

## `raw` — canonical XML

| Field         | Type   | Source                            | Notes |
|---------------|--------|-----------------------------------|-------|
| `raw.format`  | `"drawio-mxfile-xml"`               | constant tag |
| `raw.data`    | str    | `getFileData(true, ..., uncompressed=true)` | the exact bytes drawio would save |

This is the canonical persistent state. Anything in the parsed `state.document`
tree can be cross-checked against the XML. Useful when you want byte-stable
fingerprinting (hash this for "diagram unchanged?" checks).

---

## `state.document` — parsed document tree

Every cell of every page, normalized into Python-friendly dicts.

### `state.document.pages[i]`

| Field   | Type | Notes |
|---------|------|-------|
| `id`    | str  | drawio's page id (e.g. `"page-1"`) |
| `name`  | str  | tab label |
| `layers`| list | see below |
| `cells` | list | every cell on the page, including layer cells themselves |
| `background` | str/null | `<mxGraphModel background="...">` attribute; hex color or null if unset |

### `state.document.pages[i].layers[j]`

| Field      | Type | Notes |
|------------|------|-------|
| `id`       | str  | the layer cell's id (often `"1"` for the default layer) |
| `name`     | str  | label of the layer cell (defaults to `"Background"` for id=1 when empty) |
| `visible`  | bool | layer visibility toggle |
| `locked`   | bool | parsed from `style="locked=1"` on the layer cell |
| `cell_ids` | list | every non-layer cell whose ancestor chain ends in this layer |

### `state.document.pages[i].cells[k]`

The hot table — these are the bulk of state queries.

| Field          | Type            | Notes |
|----------------|-----------------|-------|
| `id`           | str             | drawio cell id |
| `parent`       | str/null        | parent cell id; `"0"` = model root (so the cell *is* a layer) |
| `layer_id`     | str/null        | resolved ancestor-walk: which layer this cell belongs to |
| `vertex`       | bool            | true for shape cells |
| `edge`         | bool            | true for connectors |
| `value`        | str             | label text (also fills user-object `label` attribute) |
| `style_raw`    | str             | raw style string |
| `style_base`   | str/null        | named base style if any (`"swimlane"`, `"endArrow"`, ...) |
| `style`        | dict[str, str]  | parsed `key=value` pairs, **plus** any user-object custom attributes |
| `geometry`     | dict/null       | see below |
| `source`       | str/null        | edge source cell id |
| `target`       | str/null        | edge target cell id |
| `visible`      | bool            | per-cell visibility |
| `collapsed`    | bool            | container collapsed state |
| `connectable`  | bool            | whether edges may attach |

### `state.document.pages[i].cells[k].geometry`

| Field            | Type           | Notes |
|------------------|----------------|-------|
| `x`, `y`         | float/null     | top-left in graph coordinates (or relative position if `relative=True`) |
| `width`, `height`| float/null     | bounds; null for some edges |
| `relative`       | bool           | true when the cell is anchored as a child (e.g. label on an edge) |
| `source_point`   | (x,y)/null     | endpoint for unattached edge source |
| `target_point`   | (x,y)/null     | endpoint for unattached edge target |
| `points`         | list[(x,y)]    | edge waypoints, in order |
| `offset`         | (x,y)/null     | label offset |

---

## `state.ui` — volatile UI / view state

| Field                       | Type       | Source (JS) | Notes |
|-----------------------------|------------|-------------|-------|
| `state.ui.active_page`      | str/null   | `ui.currentPage.getId()` | which page tab is shown |
| `state.ui.pages`            | list       | `ui.pages.map(p => {id, name})` | duplicates `document.pages` id/name; mirrored here for cheap UI-only queries |
| `state.ui.selection`        | list[str]  | `graph.getSelectionCells()` | currently selected cell ids |
| `state.ui.editing.active`   | bool       | `graph.cellEditor.editingCell` | true while user is typing in a cell |
| `state.ui.editing.cell_id`  | str/null   | same                             | the cell being edited |
| `state.ui.view.scale`       | float      | `graph.view.scale` | zoom factor |
| `state.ui.view.translate_x` | float      | `graph.view.translate.x` | pan offset |
| `state.ui.view.translate_y` | float      | `graph.view.translate.y` | pan offset |
| `state.ui.view.grid_enabled`| bool       | `graph.gridEnabled` | grid overlay |
| `state.ui.view.page_visible`| bool       | `graph.pageVisible` | page-break overlay |
| `state.ui.dark_mode`        | bool/null  | `ui.isDarkMode()` | UI theme |

---

## `state.file` — file-level flags not in meta

| Field                     | Type      | Notes |
|---------------------------|-----------|-------|
| `state.file.read_only`    | bool/null | true when the open file is not editable |

---

## `state.undo`

| Field                      | Type     | Notes |
|----------------------------|----------|-------|
| `state.undo.undo_count`    | int/null | size of `editor.undoManager.history` |
| `state.undo.index`         | int/null | `indexOfNextAdd` — how many of those have been replayed |

`undo_count - index` ≈ available redo steps.

---

## `extra`

| Field                  | Type      | Notes |
|------------------------|-----------|-------|
| `extra.probe_errors`   | list[str] | per-field JS errors caught inside the probe; empty if everything succeeded |

If a snapshot looks suspiciously sparse, check this list first.

---

## Task Patterns — which fields each task type needs

This is the cheat sheet for evaluator authors. Map your task to a pattern below
and use the listed fields.

| Task pattern                              | Required fields                                                                 |
|-------------------------------------------|---------------------------------------------------------------------------------|
| "set fill / stroke / font color to X"     | `cells[].style.fillColor` / `strokeColor` / `fontColor`                          |
| "resize a shape to W×H"                   | `cells[].geometry.width`, `geometry.height`                                      |
| "move a shape to (x,y)"                   | `cells[].geometry.x`, `geometry.y`                                               |
| "rotate / flip a shape"                   | `cells[].style.rotation` / `flipH` / `flipV` / `direction`                       |
| "rename / re-label a cell"                | `cells[].value`                                                                  |
| "add N shapes / specific shape kinds"     | filter `cells[].vertex` + `style_base` / `style.shape`; count                    |
| "add an edge from A to B"                 | `cells[].edge`, `source`, `target` — chase by `value`/style on referenced cells |
| "group selected cells"                    | new vertex with `style_base == "group"` (or `style.group=1`); children's `parent` updated to it |
| "create a new layer"                      | new entry in `pages[].layers` whose `id != "1"`                                  |
| "lock a layer"                            | `pages[].layers[].locked == True`                                                |
| "hide a layer"                            | `pages[].layers[].visible == False`                                              |
| "nest layers / move cell across layers"   | compare `cells[].layer_id` pre vs post                                           |
| "create a new page"                       | `pages` length grows; new entry's `id` not in pre-snapshot                       |
| "switch active page"                      | `ui.active_page` differs from pre                                                |
| "apply auto-layout"                       | bulk change in `cells[].geometry.x/y` while ids and styles are unchanged         |
| "save file"                               | `meta.modified` transitions True → False; window title/filename stable           |
| "copy-paste style"                        | one cell's parsed `style` becomes a superset/subset of another's                 |
| "open a specific template"                | new cells appear with template-marker `style_base` (e.g. "swimlane", "table")    |
| "custom-library shape inserted"           | new vertex whose `style_base` matches a non-stock value                          |
| "sketch / handDrawn style turned on"      | `style.sketch == "1"` on the target cells                                        |
| "set a custom attribute on a shape"       | parsed `style` will contain user-object attrs; check the specific key             |
| "swimlane lanes added / renamed"          | cells with `style_base == "swimlane"`; their `value` and child structure         |
| "rename a field in an ER/table shape"     | see **Table / ER Diagram** note below                                            |
| "add a field to an ER/table shape"        | see **Table / ER Diagram** note below                                            |
| "did the user undo recently?"             | `state.undo.index` decreased between snapshots                                   |
| "set page background color"              | `pages[].background`                                                              |

Anything not covered by these patterns: read the cell tree directly. The
parsed `state.document` is complete in the sense that every byte of the saved
mxfile is reachable from it.

---

## Table / ER Diagram shapes — critical note

In drawio database/ER diagrams (shapes with `style.shape == "table"`), the
table is a **container cell** and each field is a **separate child cell**.
Fields are **NOT** stored in `style["fields"]` or any style attribute.

Structure (3 levels, all cells in `page.cells`):

```
cell  id="users_table"  value="users"       style.shape="table"   ← table header
  └─ cell  id="row1"    value=""            style.shape="tableRow" ← row wrapper
       ├─ cell  id="pk_col"  value="PK"     style.shape="partialRectangle"
       └─ cell  id="id_col"  value="id"     style.shape="partialRectangle"  ← field name
  └─ cell  id="row2"    value=""            style.shape="tableRow"
       ├─ cell  id="col3"    value=""
       └─ cell  id="col4"    value="email"  style.shape="partialRectangle"
```

To read field names of a table:

```python
# DO THIS:
table = h.find_cells(page, label="users", vertex=True)[0]
field_names = h.cell_values_in(page, table["id"])
# field_names == ["PK", "id", "email", ...]

# OR — when field cells may be floating at root level (inconsistent files):
all_vals = h.page_values(page)

# DON'T DO THIS (style["fields"] does not exist in drawio):
# table.get("style", {}).get("fields", "")  ← always returns ""
```

`h.cell_values_in(page, cell_id)` and `h.descendants(page, cell_id)` are
available in `_base.py` for this purpose.

---

## What is **not** captured

For honesty's sake:

- Cursor pixel positions, hover state, tooltip text — these are pure DOM state
  inside the diagram canvas, not in the data model. Need to extend `_VOLATILE_JS`.
- Format panel slider intermediate values during drag — only the committed style
  ends up in the model.
- Clipboard content — not part of the editor; would need OS-level access.
- Per-cell change history (who set this style, when) — drawio's undo log carries
  *operations* not *attribution*. The snapshot is a stateless picture.
