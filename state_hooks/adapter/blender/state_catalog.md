# Blender State Catalog

Blender ships a full embedded CPython interpreter (`bpy`), but it does
**not** expose an IPC, debug, or HTTP endpoint that we could read state
from. We bring that surface up ourselves: launch Blender with a startup
script (`helper_blender_server.py`) that opens a TCP server on
`127.0.0.1:9333`, accepts line-delimited JSON requests, and `eval`s them
against the live `bpy` API.

Launch:

```
blender --python state_hooks/blender/helper_blender_server.py
```

(Add `-- --port=9334` after `--` to override the port.)

The adapter sends a single batched `eval` expression each snapshot, so the
round-trip is O(1) regardless of scene complexity.

---

## Snapshot shape

```
CanonicalState
├── meta
│   ├── software : "blender"
│   ├── app_version : "4.2.0 ..."   from bpy.app.version_string
│   ├── filename : ".../scene.blend" or null
│   └── modified : bool             bpy.data.is_dirty
├── state
│   ├── app          : { version, blend_path, is_dirty, ... }
│   ├── scene        : { name, frame_current, render_engine, resolution, active_object, mode }
│   ├── objects      : [ { name, type, location, rotation, scale, modifiers, mesh?, curve?, camera?, light? } ]
│   ├── selection    : { selected_names, active_name }
│   ├── materials    : [ { name, use_nodes, users } ]
│   └── collections  : [ { name, object_count, child_count, hide_viewport } ]
├── raw  : null                     `.blend` is binary; not exposed as raw
└── extra
    ├── host : str
    ├── port : int
    └── probe_errors : [str]
```

The object list is capped at 500 entries and materials/collections at 200
each. The cap lives in `_SNAPSHOT_CODE` in `adapter.py` — bump it if a
target scene is bigger.

## `state.app`

| Field          | bpy source                  | Notes |
|----------------|------------------------------|-------|
| `version`      | `bpy.app.version`            | tuple, e.g. `[4, 2, 0]` |
| `version_str`  | `bpy.app.version_string`     | string for display |
| `build_branch` | `bpy.app.build_branch`       | which branch the build came from |
| `blend_path`   | `bpy.data.filepath`          | path to the open `.blend`; null if unsaved |
| `is_dirty`     | `bpy.data.is_dirty`          | unsaved-changes flag |

## `state.scene`

| Field          | bpy source                                  | Notes |
|----------------|----------------------------------------------|-------|
| `name`         | `bpy.context.scene.name`                    | active scene |
| `frame_current`| `scene.frame_current`                       | playhead |
| `frame_start`  | `scene.frame_start`                         | timeline |
| `frame_end`    | `scene.frame_end`                           | timeline |
| `render_engine`| `scene.render.engine`                       | e.g. `CYCLES`, `BLENDER_EEVEE_NEXT` |
| `resolution_x` | `scene.render.resolution_x`                 | pixels |
| `resolution_y` | `scene.render.resolution_y`                 | pixels |
| `active_object`| `view_layer.objects.active.name`            | nullable |
| `mode`         | `bpy.context.mode`                          | `OBJECT`/`EDIT_MESH`/`SCULPT`/... |

## `state.objects`

Each object emits a base record plus a type-specific sub-record. Fields
present on all objects:

| Field      | Source                                | Notes |
|------------|----------------------------------------|-------|
| `name`     | `o.name`                              | unique within the data-block |
| `type`     | `o.type`                              | `MESH`/`CURVE`/`CAMERA`/`LIGHT`/`EMPTY`/... |
| `location` | `o.location` (coerced)                | 3-vec |
| `rotation` | `o.rotation_euler`                    | 3-vec radians |
| `scale`    | `o.scale`                             | 3-vec |
| `visible`  | `o.visible_get()`                     | viewport visibility |
| `selected` | `o.select_get()`                      | UI selection |
| `parent`   | `o.parent.name` or null               | |
| `modifiers`| list, see below                       | per-modifier dict |

`modifiers[i]` has:

| Field           | Source                          | Notes |
|-----------------|----------------------------------|-------|
| `name`          | `m.name`                        | |
| `type`          | `m.type`                        | `SOLIDIFY`/`BEVEL`/`SUBSURF`/... |
| `show_viewport` | `m.show_viewport`               | |
| `props`         | per-type props subset           | thickness/width/levels/factor for the common ones; extend in `_SNAPSHOT_CODE` |

Type-specific sub-records (each is null when not applicable):

- `mesh`: `{ vertex_count, edge_count, polygon_count, material_slots }`
- `curve`: `{ bevel_depth, spline_count, splines: [{type, is_cyclic}] }`
- `camera`: `{ lens, sensor_width, clip_start, clip_end }`
- `light`: `{ type, energy, color }`

## `state.selection`

| Field            | Source                            | Notes |
|------------------|------------------------------------|-------|
| `selected_names` | `[o.name for o in bpy.context.selected_objects]` | |
| `active_name`    | `bpy.context.active_object.name`  | nullable |

## `state.materials` and `state.collections`

Flat list summaries. If a task needs the material node tree, extend the
batched eval or do a one-shot probe via the same client:
`client.eval("[n.bl_idname for n in bpy.data.materials['Mat'].node_tree.nodes]")`.

---

## Task patterns → fields

| Task type                                              | Fields |
|--------------------------------------------------------|--------|
| "delete the default cube"                              | absence of `objects[name='Cube']` |
| "add a UV sphere named X"                              | `objects[].name == X`, `.type=='MESH'`, `.mesh.vertex_count == 482` |
| "move the camera to (x,y,z)"                           | `objects[Camera].location` |
| "apply Solidify with thickness T to object X"          | `objects[X].modifiers[type==SOLIDIFY].props.thickness` |
| "switch render engine to Cycles"                       | `scene.render_engine` |
| "set resolution to 1920×1080"                          | `scene.resolution_x`, `scene.resolution_y` |
| "enter edit mode"                                      | `scene.mode == 'EDIT_MESH'` |
| "rename X to Y"                                        | `objects[].name` |
| "build a curve with bevel_depth = 4"                   | `objects[X].curve.bevel_depth` |
| "make a bezier circle (cyclic bezier spline)"          | `objects[X].curve.splines[i].type == 'BEZIER' and is_cyclic == True` |
| "advance playhead to frame N"                          | `scene.frame_current` |

---

## What is NOT captured

- **Custom property tree on objects/scenes.** `o["my_prop"]` is reachable
  via the bpy socket but not flattened into the snapshot.
- **3D viewport state (camera angle, region size, focal point, gizmo
  visibility).** Lives in `Window/Area/Region/SpaceView3D`; would need a
  dedicated namespace if a task targets it.
- **Node-tree contents** for materials, geometry-nodes, shader graphs.
  Reachable via one-off `client.eval(...)` but not in the snapshot.
- **Sculpt brush state, weight-paint state, animation curve handles.**
  Same reason — extend when needed.
- **Render result image** — large binary, not transferred over the socket.
- **Add-on activation state** beyond what `bpy.context.preferences.addons`
  exposes.

## How to extend

Edit `_SNAPSHOT_CODE` in `state_hooks/blender/adapter.py`. The expression
must:
- be a single expression (it's `eval`'d, not `exec`'d),
- return a dict that becomes `payload`,
- coerce non-JSON-serializable values via the `_coerce` helper provided by
  the helper server.

If you find yourself adding "for X in Y for Z in W" with depth > 2 inline,
consider sending an `exec` to define a Python helper inside Blender and
then `eval`ing it — that's why the transport supports both.
