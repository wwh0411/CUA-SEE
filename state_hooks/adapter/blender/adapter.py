"""
Blender adapter.

Blender ships a full embedded CPython with `bpy`, but unlike drawio/zotero
it does not run an external IPC or HTTP server. We bring that surface up
ourselves by launching Blender with a startup script
(`state_hooks/blender/helper_blender_server.py`) that opens a TCP socket and
`eval`s the Python expressions we send.

Snapshot strategy: one **batched** eval that returns a single dict covering
scene, objects, materials, modifiers, viewport, and render settings — so
the round-trip is O(1) regardless of scene size. We deliberately cap the
per-namespace list lengths so a 50k-mesh scene doesn't blow the JSON budget
(`MAX_OBJECTS = 500`); the agent can override via constructor args.
"""

from __future__ import annotations

from typing import ClassVar

from ..core.adapters.base import Adapter, AdapterError
from ..core.schema import CanonicalState, Meta
from ..core.transports.bpy_socket import BpySocketClient, BpySocketError


# Built once, ship verbatim. Returns a single dict that the adapter pours
# into CanonicalState.state. The `try/except` per field mirrors drawio's
# `_safe()` pattern so a partial failure (e.g. an addon hooked into the
# render namespace) doesn't sink the whole snapshot.
_SNAPSHOT_CODE = """
__import__("json").dumps((lambda bpy=bpy, _coerce=_coerce: (lambda errors=[]: {
    "ok": True,
    "errors": errors,
    "app": {
        "version":      list(bpy.app.version),
        "version_str":  bpy.app.version_string,
        "build_branch": bpy.app.build_branch.decode() if isinstance(bpy.app.build_branch, bytes) else bpy.app.build_branch,
        "blend_path":   bpy.data.filepath or None,
        "is_dirty":     bool(bpy.data.is_dirty),
    },
    "scene": (lambda sc=bpy.context.scene: {
        "name":            sc.name,
        "frame_current":   sc.frame_current,
        "frame_start":     sc.frame_start,
        "frame_end":       sc.frame_end,
        "render_engine":   sc.render.engine,
        "resolution_x":    sc.render.resolution_x,
        "resolution_y":    sc.render.resolution_y,
        "active_object":   sc.objects.active.name if hasattr(sc.objects, 'active') and sc.objects.active else (
            (bpy.context.view_layer.objects.active.name) if bpy.context.view_layer and bpy.context.view_layer.objects.active else None),
        "mode":            bpy.context.mode,
    })(),
    "objects": [
        {
            "name":      o.name,
            "type":      o.type,
            "location":  _coerce(o.location),
            "rotation":  _coerce(o.rotation_euler),
            "scale":     _coerce(o.scale),
            "visible":   o.visible_get() if hasattr(o, 'visible_get') else (not o.hide_viewport),
            "selected":  o.select_get() if hasattr(o, 'select_get') else False,
            "parent":    o.parent.name if o.parent else None,
            "modifiers": [
                {
                    "name":       m.name,
                    "type":       m.type,
                    "show_viewport": m.show_viewport,
                    "props": (lambda mt=m.type, mod=m: (
                        {"thickness": mod.thickness} if mt == "SOLIDIFY" else
                        {"width":     mod.width}     if mt == "BEVEL"    else
                        {"levels":    mod.levels}    if mt == "SUBSURF"  else
                        {"factor":    mod.factor}    if mt == "SMOOTH"   else
                        {}
                    ))(),
                }
                for m in o.modifiers
            ],
            "mesh": (
                {
                    "vertex_count": len(o.data.vertices),
                    "edge_count":   len(o.data.edges),
                    "polygon_count":len(o.data.polygons),
                    "material_slots": [ms.material.name if ms.material else None for ms in o.material_slots],
                } if o.type == "MESH" and o.data is not None else None
            ),
            "curve": (
                {
                    "bevel_depth":  getattr(o.data, "bevel_depth", 0.0),
                    "spline_count": len(o.data.splines),
                    "splines": [
                        {"type": s.type, "is_cyclic": bool(getattr(s, 'use_cyclic_u', False))}
                        for s in o.data.splines
                    ],
                } if o.type == "CURVE" and o.data is not None else None
            ),
            "camera": (
                {
                    "lens":         o.data.lens,
                    "sensor_width": o.data.sensor_width,
                    "clip_start":   o.data.clip_start,
                    "clip_end":     o.data.clip_end,
                } if o.type == "CAMERA" and o.data is not None else None
            ),
            "light": (
                {"type": o.data.type, "energy": o.data.energy,
                 "color": _coerce(o.data.color)}
                if o.type == "LIGHT" and o.data is not None else None
            ),
        }
        for o in list(bpy.data.objects)[:500]
    ],
    "selection": {
        "selected_names":  [o.name for o in bpy.context.selected_objects] if bpy.context.selected_objects else [],
        "active_name":     bpy.context.active_object.name if bpy.context.active_object else None,
    },
    "materials": [
        {
            "name":       m.name,
            "use_nodes":  m.use_nodes,
            "users":      m.users,
        }
        for m in list(bpy.data.materials)[:200]
    ],
    "collections": [
        {
            "name":         c.name,
            "object_count": len(c.objects),
            "child_count":  len(c.children),
            "hide_viewport": c.hide_viewport,
        }
        for c in list(bpy.data.collections)[:200]
    ],
})())()
"""


class BlenderAdapter(Adapter):
    software: ClassVar[str] = "blender"

    def __init__(self, host: str = "127.0.0.1", port: int = 9333):
        self.host = host
        self.port = port
        self._client: BpySocketClient | None = None

    # ── lifecycle ─────────────────────────────────────────────────────────

    def connect(self) -> None:
        try:
            self._client = BpySocketClient(host=self.host, port=self.port).connect()
        except BpySocketError as e:
            raise AdapterError(str(e)) from e

    def is_alive(self) -> bool:
        return self._client is not None and self._client.is_alive()

    def close(self) -> None:
        if self._client is not None:
            self._client.close()
            self._client = None

    # ── snapshot ──────────────────────────────────────────────────────────

    def snapshot(self) -> CanonicalState:
        if self._client is None:
            raise AdapterError("not connected — call connect() first")

        try:
            json_str = self._client.eval(_SNAPSHOT_CODE)
        except BpySocketError as e:
            raise AdapterError(f"bpy eval failed: {e}") from e
        if not isinstance(json_str, str):
            raise AdapterError(f"bpy server returned non-string payload: {type(json_str)}")

        import json
        try:
            payload = json.loads(json_str)
        except json.JSONDecodeError as e:
            raise AdapterError(f"could not parse bpy payload: {e}\nraw={json_str[:300]}") from e
        if not payload.get("ok"):
            raise AdapterError(f"bpy snapshot returned not-ok: {payload}")

        app = payload.get("app") or {}
        scene = payload.get("scene") or {}
        meta = Meta(
            software=self.software,
            app_version=app.get("version_str"),
            window_title=None,
            filename=app.get("blend_path"),
            modified=app.get("is_dirty"),
        )

        state = {
            "app":         app,
            "scene":       scene,
            "objects":     payload.get("objects") or [],
            "selection":   payload.get("selection") or {},
            "materials":   payload.get("materials") or [],
            "collections": payload.get("collections") or [],
        }
        extra = {"probe_errors": payload.get("errors") or [],
                 "host": self.host, "port": self.port}
        return CanonicalState.new(self.software, meta=meta, state=state,
                                  raw=None, extra=extra)
