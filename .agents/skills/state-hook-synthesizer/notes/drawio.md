---
name: notes-drawio
description: >
  drawio synthesis pipeline knowledge: live mode CDP JavaScript patterns,
  diff mode workflow, cell structure, known bugs and their fixes.
  Read by state-hook-synthesizer before spawning sub-agents for drawio tasks.
---

# drawio Synthesis Notes

## Connection

- Protocol: CDP (Chrome DevTools Protocol) via `state_hooks/core/transports/cdp.py`
- Default port: **9222**
- Launch: drawio desktop must be started with `--remote-debugging-port=9222`
- Verify connection: `curl -s http://localhost:9222/json/list`
- Adapter: `state_hooks/drawio/adapter.py`

## Recommended Mode Configuration

```
fixture_mode = "live"     (live CDP execution → real cell IDs)
pipeline_mode = "diff"    (capture PRE→POST diff to inform verifier generation)
```

**Why live mode**: LLM-generated PASS XML has fake cell IDs (e.g. `id="abc123"`)
that bear no relation to real drawio file cell IDs (e.g. `id="2"`, `id="5"`).
Verifiers generated from fake IDs fail immediately on real files. Live mode
executes a real CDP script in drawio, snapshots the actual resulting state, and
the verifier is generated against real cell IDs and real style values.

## CDP JavaScript Patterns for Pass Code

### Access the drawio graph object

```javascript
// Option 1: via mxApplication (newer drawio)
const ui = window.mxApplication?.editors?.[0];
const graph = ui?.editor?.graph;

// Option 2: via global Editor (older drawio)
const graph = window.Editor?.editors?.[0]?.editor?.graph ?? window.__mxEditor?.graph;

// Fallback — works in most versions:
const graph = Object.values(window).find(v => v?.constructor?.name === 'Graph'
    && typeof v.model?.cells === 'object');
```

### Find a cell by label (handles HTML-wrapped labels)

```javascript
// drawio labels may be stored as "<font style='...'>Label</font>"
// Use this helper to find by visible text:
function findCellByLabel(graph, labelText) {
    const cells = graph.model.cells;
    for (const id in cells) {
        const cell = cells[id];
        if (!cell || !cell.value) continue;
        const raw = typeof cell.value === 'string' ? cell.value
                  : cell.value.getAttribute?.('label') ?? '';
        // Strip HTML
        const stripped = raw.replace(/<[^>]+>/g, '').replace(/&amp;/g,'&')
                            .replace(/&lt;/g,'<').replace(/&gt;/g,'>').trim();
        if (stripped === labelText) return cell;
    }
    return null;
}
const cell = findCellByLabel(graph, "Start");
```

### Modify cell style

```javascript
// Change fill color of a cell
graph.model.beginUpdate();
try {
    const style = graph.model.getStyle(cell) || "";
    const newStyle = style.replace(/fillColor=[^;]+;?/, '')
                         + `;fillColor=#FF0000;`;
    graph.model.setStyle(cell, newStyle);
} finally {
    graph.model.endUpdate();
}
```

### Add a vertex (shape)

```javascript
graph.model.beginUpdate();
try {
    const parent = graph.getDefaultParent();
    const vertex = graph.insertVertex(parent, null, "Label", x, y, w, h,
        "rounded=1;fillColor=#dae8fc;strokeColor=#6c8ebf;");
} finally {
    graph.model.endUpdate();
}
```

### Add an edge

```javascript
graph.model.beginUpdate();
try {
    const parent = graph.getDefaultParent();
    graph.insertEdge(parent, null, "", sourceCell, targetCell,
        "edgeStyle=orthogonalEdgeStyle;");
} finally {
    graph.model.endUpdate();
}
```

### Change page (tab)

```javascript
// Get all pages
const pages = graph.model.pages ?? ui?.pages;
// Switch to page by index
if (pages && pages[1]) ui.selectPage(pages[1]);
```

### Group cells

```javascript
graph.model.beginUpdate();
try {
    graph.groupCells(null, 10, selectedCells);
} finally {
    graph.model.endUpdate();
}
```

## State Catalog Quick Reference

Key paths in `04_states/PASS.json`:
```
state.document.pages[N].cells[M]
  .id         → cell ID (e.g. "2")
  .value      → label (may be HTML-wrapped)
  .style      → dict of style key-value pairs
    .fillColor    → "#RRGGBB" (may be uppercase or lowercase)
    .strokeColor
    .rounded
    .shape
    .fontSize
  .geometry   → {x, y, width, height}
  .vertex     → True for shapes
  .edge       → True for edges
  .source_id  → for edges
  .target_id  → for edges

state.meta.modified  → True in live mode (always — file not saved)
state.document.active_page_index → 0-based index of active page
```

## Verifier Patterns for drawio

### Check cell style property

```python
from state_hooks.adapter.drawio.evaluators._base import find_cells, assert_color_eq
from state_hooks.adapter.core.schema import Reason

def cp_fill_color(state: dict) -> Reason:
    pages = state.get("document", {}).get("pages", [])
    if not pages:
        return Reason(False, "no active page")
    cells = find_cells(pages[0], "Start")  # HTML-stripping built in
    if not cells:
        return Reason(False, "missing 'Start' cell")
    fill = cells[0].get("style", {}).get("fillColor")
    if fill is None:
        return Reason(False, "missing fillColor style on 'Start' cell")
    ok, msg = assert_color_eq(fill, "#FF0000")
    return Reason(ok, msg)
```

### Check edge connection

```python
def cp_edge_connected(state: dict) -> Reason:
    pages = state.get("document", {}).get("pages", [])
    if not pages: return Reason(False, "no active page")
    cells = pages[0].get("cells", [])
    src = next((c for c in cells if c.get("value","").replace("<[^>]+>","").strip() == "A"), None)
    dst = next((c for c in cells if c.get("value","").replace("<[^>]+>","").strip() == "B"), None)
    if not src or not dst: return Reason(False, "missing cell A or B")
    edges = [c for c in cells if c.get("edge") and
             c.get("source_id") == src["id"] and c.get("target_id") == dst["id"]]
    if not edges: return Reason(False, "no edge from A to B")
    return Reason(True, "ok")
```

## Known Bugs and Fixes

### Bug 1: HTML-wrapped cell labels (FIXED in `_base.py`)
**Symptom**: `find_cells(page, "Начало")` returns empty even though cell exists.
**Root cause**: User applied custom font → cell value stored as `<font style="...">Начало</font>`.
**Fix**: `find_cells` in `state_hooks/drawio/evaluators/_base.py` strips HTML before
comparing. If you see a cell-not-found failure, check if the label might be HTML-wrapped.
Never compare `cell["value"] == "Label"` directly — always use `find_cells`.

### Bug 2: LLM-generated PASS XML has fake cell IDs
**Symptom**: Verifier generates correctly but scores 0 on real files.
**Root cause**: LLM assigns UUIDs or sequential IDs that don't match real drawio IDs.
**Fix**: Use live mode (CDP execution). Real IDs are captured in PASS.json.

### Bug 3: CDP JS modifies style but snapshot shows old value
**Symptom**: CDP script executes without error, returns "done", but PASS.json still
shows old style.
**Root cause**: Modification was not wrapped in `graph.model.beginUpdate()/endUpdate()`
→ model changed but not committed.
**Fix**: Always wrap mutations in `beginUpdate()` / `endUpdate()`.

### Bug 4: CDP script crashes renderer silently
**Symptom**: CDP evaluate succeeds, returns `undefined`, but state not changed.
**Root cause**: Exception thrown inside CDP script swallowed by renderer.
**Fix**: Wrap in try/catch and return error string:
```javascript
try {
  // ... your code ...
  return "ok";
} catch(e) {
  return "ERROR: " + e.message;
}
```
If return value starts with "ERROR:" → pass code failed → report to controller.

## Instructions File

Path: `task_synthesis/output/drawio/runs/<N>/instructions.json`

Format:
```json
[
  {
    "instruction": "Add a diamond shape labeled 'Decision' ...",
    "source_file": {"name": "flow.xml", "content": "<mxGraphModel>..."}
  }
]
```

The `source_file.content` is the starting XML loaded into drawio before pass
code executes.

## Source XML Handling

If `source_xml` is provided, it contains the initial canvas state.
Pass code should start from this state and apply modifications.
The drawio adapter loads source XML via `editorUi.openFile(xmlString)` before
executing CDP pass code.

## What Is NOT Captured

- Cursor pixel position
- Format panel slider mid-drag state
- Clipboard contents
- Undo history depth (only that undo is available via `meta.modified`)
- Individual undo steps

## `assert_color_eq` Reference

```python
# state_hooks/drawio/evaluators/_base.py
def assert_color_eq(actual: str, expected: str) -> tuple[bool, str]:
    """Case-insensitive hex color comparison."""
    if actual.lower() == expected.lower():
        return True, "ok"
    return False, f"expected {expected!r}, got {actual!r}"
```

Always use this for color comparisons. Never `assert actual == "#FF0000"`.
