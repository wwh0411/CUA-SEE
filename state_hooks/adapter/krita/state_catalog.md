# Krita State Catalog

Krita is a Qt-based painting app with an embedded CPython API ("PyKrita").
There is no external IPC; we bring up that surface ourselves with a tiny
PyKrita extension shipped alongside this adapter:

```
state_hooks/krita/pykrita_helper/
├── state_hooks_helper.desktop
└── state_hooks_helper/
    ├── __init__.py        ← Extension registration
    └── server.py          ← TCP eval server on 127.0.0.1:9335
```

Install by copying both into Krita's pykrita folder:

- Linux:   `~/.local/share/krita/pykrita/`
- macOS:   `~/Library/Application Support/krita/pykrita/`
- Windows: `%APPDATA%/krita/pykrita/`

Then **Settings → Configure Krita → Python Plugin Manager → enable
"OS-Gym State Hooks Helper" → restart Krita**.

Override the port with `OS_GYM_KRITA_HOOK_PORT=NNN` before launching Krita.

The adapter runs one batched eval per snapshot (O(1) round-trips
regardless of how many layers). The `_safe(f, default)` helper wraps every
field that might raise — a missing or version-specific API call returns the
default (usually `None`) rather than aborting the whole snapshot.

---

## Snapshot shape

```
CanonicalState
├── meta
│   ├── software : "krita"
│   ├── app_version : str            from Krita.version()
│   ├── filename : active doc's path or null
│   └── modified : bool              active doc's modified()
├── state
│   ├── app             : { version }
│   ├── active_document : (see below — extensive)
│   ├── documents       : [ { name, file_path, width, height, modified,
│   │                         color_model, color_depth } ]
│   ├── view            : (see below — brush, colors, canvas)
│   └── window          : { view_count, views[] }
├── raw  : null                      .kra is binary; not exposed as raw
└── extra
    ├── host : str
    ├── port : int
    └── probe_errors : [str]
```

---

## `state.app`

| Field     | Source              | Notes |
|-----------|----------------------|-------|
| `version` | `Krita.version()`   | e.g. `"5.2.0"` |

---

## `state.active_document`

null when no document is open.

### Document-level fields

| Field               | Source                              | Notes |
|---------------------|--------------------------------------|-------|
| `name`              | `Document.name()`                   | document title |
| `file_path`         | `Document.fileName()`               | null when unsaved |
| `width`             | `Document.width()`                  | px |
| `height`            | `Document.height()`                 | px |
| `x_resolution`      | `Document.xRes()`                   | DPI (float) |
| `y_resolution`      | `Document.yRes()`                   | DPI (float) |
| `resolution`        | `Document.resolution()`             | DPI (int, legacy) |
| `modified`          | `Document.modified()`               | bool |
| `color_model`       | `Document.colorModel()`             | `RGBA` / `CMYKA` / `GRAYA` / … |
| `color_depth`       | `Document.colorDepth()`             | `U8` / `U16` / `F16` / `F32` |
| `color_profile`     | `Document.colorProfile()`           | ICC profile name |
| `x_offset`          | `Document.xOffset()`                | canvas left edge in px |
| `y_offset`          | `Document.yOffset()`                | canvas top edge in px |
| `background_color`  | `Document.backgroundColor()`        | `[R,G,B,A]` 0–255 |

### `active_document.active_node`

The currently active layer/mask. null if none.

| Field           | Source                            | Notes |
|-----------------|------------------------------------|----|
| `name`          | `Node.name()`                     | |
| `type`          | `Node.type()`                     | see layer types below |
| `visible`       | `Node.visible()`                  | bool |
| `locked`        | `Node.locked()`                   | bool |
| `opacity`       | `Node.opacity()`                  | 0–255 |
| `blending_mode` | `Node.blendingMode()`             | e.g. `normal`, `multiply` |
| `alpha_locked`  | `Node.alphaLocked()`              | bool; false for non-paint layers |
| `inherit_alpha` | `Node.inheritAlpha()`             | bool |
| `collapsed`     | `Node.collapsed()`                | bool (groups) |
| `color_label`   | `Node.colorLabel()`               | int 0–n |
| `animated`      | `Node.animated()`                 | bool |
| `pass_through`  | `Node.passThroughMode()`          | bool; null for non-group layers |
| `color_model`   | `Node.colorModel()`               | per-node colorspace |
| `color_depth`   | `Node.colorDepth()`               | per-node depth |
| `child_count`   | `len(Node.childNodes())`          | |
| `filter_name`   | `Node.filter().name()`            | filter/fill layer only; null for other types |
| `filter_config` | `Node.filter().configuration().properties()` | dict of filter parameters; null for non-filter layers |

### `active_document.selection_bounds`

null if no global selection.

| Field    | Source          |
|----------|-----------------|
| `x`      | `Selection.x()` |
| `y`      | `Selection.y()` |
| `width`  | `Selection.width()` |
| `height` | `Selection.height()` |

### `active_document.animation`

| Field            | Source                              | Notes |
|------------------|--------------------------------------|-------|
| `fps`            | `Document.framesPerSecond()`        | frames per second |
| `current_frame`  | `Document.currentTime()`            | current playhead frame |
| `start_frame`    | `Document.fullClipRangeStartTime()` | full clip start |
| `end_frame`      | `Document.fullClipRangeEndTime()`   | full clip end |
| `playback_start` | `Document.playBackStartTime()`      | playback range start |
| `playback_end`   | `Document.playBackEndTime()`        | playback range end |

### `active_document.grid`

null if `gridConfig()` raises (older Krita builds).

| Field         | Source                           | Notes |
|---------------|----------------------------------|-------|
| `visible`     | `GridConfig.visible()`           | bool |
| `snap`        | `GridConfig.snap()`              | bool |
| `type`        | `GridConfig.type()`              | `rectangular` / `isometric` / `isometric_legacy` |
| `spacing_x`   | `GridConfig.spacing().x()`       | px |
| `spacing_y`   | `GridConfig.spacing().y()`       | px |
| `offset_x`    | `GridConfig.offset().x()`        | px |
| `offset_y`    | `GridConfig.offset().y()`        | px |
| `subdivision` | `GridConfig.subdivision()`       | int |

### `active_document.guides`

null if `guidesConfig()` raises.

| Field        | Source                             | Notes |
|--------------|------------------------------------|-------|
| `visible`    | `GuidesConfig.visible()`           | bool |
| `locked`     | `GuidesConfig.locked()`            | bool |
| `snap`       | `GuidesConfig.snap()`              | bool |
| `horizontal` | `GuidesConfig.horizontalGuides()`  | list of float (px positions) |
| `vertical`   | `GuidesConfig.verticalGuides()`    | list of float |

### `active_document.layers`

Depth-first walk of `Document.topLevelNodes()`, capped at 500 nodes.

| Field           | Source                        | Notes |
|-----------------|-------------------------------|-------|
| `name`          | `Node.name()`                 | |
| `type`          | `Node.type()`                 | see types below |
| `visible`       | `Node.visible()`              | bool |
| `locked`        | `Node.locked()`               | bool |
| `opacity`       | `Node.opacity()`              | 0–255 |
| `blending_mode` | `Node.blendingMode()`         | e.g. `normal`, `multiply`, `screen` |
| `alpha_locked`  | `Node.alphaLocked()`          | bool |
| `inherit_alpha` | `Node.inheritAlpha()`         | bool |
| `collapsed`     | `Node.collapsed()`            | bool |
| `color_label`   | `Node.colorLabel()`           | int color label index |
| `animated`      | `Node.animated()`             | bool |
| `pass_through`  | `Node.passThroughMode()`      | bool; null for non-group |
| `color_model`   | `Node.colorModel()`           | per-node colorspace |
| `color_depth`   | `Node.colorDepth()`           | per-node depth |
| `depth`         | derived                       | tree depth (0 = top level) |
| `child_count`   | `len(Node.childNodes())`      | |
| `filter_name`   | `Node.filter().name()`        | filter/fill layer only; null for other types |
| `filter_config` | `Node.filter().configuration().properties()` | dict of filter parameters; null for non-filter layers |

**Layer types** (`type` field):
`paintlayer`, `grouplayer`, `filelayer`, `filterlayer`, `filllayer`,
`clonelayer`, `vectorlayer`, `transparencymask`, `filtermask`,
`transformmask`, `selectionmask`, `colorizemask`

---

## `state.documents`

List of all open documents (including inactive ones). Each entry:

| Field         | Source                  |
|---------------|-------------------------|
| `name`        | `Document.name()`       |
| `file_path`   | `Document.fileName()`   |
| `width`       | `Document.width()`      |
| `height`      | `Document.height()`     |
| `modified`    | `Document.modified()`   |
| `color_model` | `Document.colorModel()` |
| `color_depth` | `Document.colorDepth()` |

---

## `state.view`

null if no active window or view.

### Color fields

| Field                    | Source                                 | Notes |
|--------------------------|----------------------------------------|-------|
| `foreground_color`       | `View.foregroundColor().componentsOrdered()` | list of floats (normalized 0–1) |
| `background_color`       | `View.backgroundColor().componentsOrdered()` | list of floats |
| `foreground_color_model` | `View.foregroundColor().colorModel()`  | e.g. `RGBA` |
| `background_color_model` | `View.backgroundColor().colorModel()`  | |

### Brush / tool fields

| Field                       | Source                              | Notes |
|-----------------------------|--------------------------------------|-------|
| `current_brush_preset_name` | `View.currentBrushPreset().name()`  | null if no preset |
| `current_blending_mode`     | `View.currentBlendingMode()`        | e.g. `normal` |
| `current_pattern_name`      | `View.currentPattern().name()`      | null if none |
| `current_gradient_name`     | `View.currentGradient().name()`     | null if none |
| `brush_size`                | `View.brushSize()`                  | float, pixels |
| `painting_opacity`          | `View.paintingOpacity()`            | 0.0–1.0 |
| `painting_flow`             | `View.paintingFlow()`               | float |
| `brush_rotation`            | `View.brushRotation()`              | degrees |
| `eraser_mode`               | `View.eraserMode()`                 | bool |
| `global_alpha_lock`         | `View.globalAlphaLock()`            | bool |

### `view.canvas`

| Field             | Source                          | Notes |
|-------------------|---------------------------------|-------|
| `zoom_level`      | `Canvas.zoomLevel()`            | 1.0 = 100% |
| `rotation`        | `Canvas.rotation()`             | degrees |
| `mirror`          | `Canvas.mirror()`               | bool |
| `wrap_around`     | `Canvas.wrapAroundMode()`       | bool |
| `instant_preview` | `Canvas.levelOfDetailMode()`    | bool |

### `view.selected_nodes`

List of names of nodes selected in this view (`View.selectedNodes()`).

---

## `state.window`

| Field        | Source              | Notes |
|--------------|---------------------|-------|
| `view_count` | `len(Window.views())` | |
| `views`      | see below           | |

Each entry in `views`:

| Field      | Source                        |
|------------|-------------------------------|
| `doc_name` | `View.document().name()`      |
| `visible`  | `View.visible()`              |

---

## Task patterns → fields

| Task type                                           | Fields to check |
|-----------------------------------------------------|-----------------|
| "create a 1920×1080 RGB document"                   | `active_document.{width,height,color_model}` |
| "add a paint layer named X"                         | `active_document.layers[].{name,type=='paintlayer'}` |
| "lock the background layer"                         | `active_document.layers[name=='Background'].locked` |
| "set alpha lock on layer"                           | `active_document.layers[].alpha_locked` or `active_node.alpha_locked` |
| "collapse a group layer"                            | `active_document.layers[type=='grouplayer'].collapsed` |
| "enable pass-through on group"                      | `active_document.layers[type=='grouplayer'].pass_through` |
| "switch to brush preset Y"                          | `view.current_brush_preset_name` |
| "set brush size to N"                               | `view.brush_size` |
| "set painting opacity to X%"                        | `view.painting_opacity` |
| "set painting flow to X%"                           | `view.painting_flow` |
| "enable eraser mode"                                | `view.eraser_mode` |
| "zoom to 200%"                                      | `view.canvas.zoom_level` (== 2.0) |
| "rotate canvas to 45°"                              | `view.canvas.rotation` |
| "enable mirror mode"                                | `view.canvas.mirror` |
| "enable wrap-around mode"                           | `view.canvas.wrap_around` |
| "set the blending mode to multiply"                 | `view.current_blending_mode` |
| "set foreground color to red"                       | `view.foreground_color` (components) |
| "make a selection of size W×H"                      | `active_document.selection_bounds.{width,height}` |
| "go to frame N"                                     | `active_document.animation.current_frame` |
| "set FPS to N"                                      | `active_document.animation.fps` |
| "show the grid"                                     | `active_document.grid.visible` |
| "snap to grid"                                      | `active_document.grid.snap` |
| "set grid spacing to N"                             | `active_document.grid.spacing_x / spacing_y` |
| "add horizontal guide at Y"                         | `active_document.guides.horizontal` |
| "open file Z.kra"                                   | `active_document.file_path` or `documents[].file_path` |
| "set document resolution to 300 DPI"                | `active_document.x_resolution` |
| "add a filter layer with X filter"                  | `active_document.layers[type=='filterlayer'].{filter_name, filter_config}` |
| "apply Color Balance to filter layer"               | `layers[].filter_name == 'colorbalance'` + `filter_config` properties |

---

## What is NOT captured

- **Pixel data.** Layer rasters are not transferred — too large. Use a
  one-off eval calling `node.projectionPixelData(...)` writing to disk.
- **Filter parameters / generator settings**: `filter_name` and `filter_config`
  are now captured for `filterlayer` and `filtermask` nodes via `Node.filter()`.
- **Tool option state** (smoothing settings, stabilizer options).
- **Tablet / pressure mapping configuration.**
- **Palette / swatch state.**
- **Undo stack depth.** Not exposed via PyKrita scripting API.
- **Currently active tool name.** PyKrita does not expose the active
  toolbox tool directly (only through QAction introspection which is
  fragile).

## How to extend

Edit `_SNAPSHOT_CODE` in `state_hooks/krita/adapter.py`. Anything writable
in PyKrita is reachable. Wrap every new field with `_safe(lambda: ..., None)`
so a missing API on a different Krita version returns `None` instead of
aborting the whole snapshot.
