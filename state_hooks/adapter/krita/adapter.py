"""
Krita adapter.

Krita has a Qt UI but ships an embedded CPython interpreter ("PyKrita")
with a full scripting API (Krita, Document, Node, Resource, View, ...).
There is no external IPC port, so — like Blender — we ship a tiny PyKrita
extension (`state_hooks/krita/pykrita_helper/`) that, once installed and
enabled, opens a TCP server on 127.0.0.1:9335 and accepts JSON eval
requests.

Per snapshot we run a single batched eval that returns one dict covering:

  - active document: path, dimensions, colorspace (model/depth/profile),
    resolution, offsets, background color, metadata
  - active node (currently selected layer): all properties including
    alpha_locked, inherit_alpha, collapsed, color_label, animated,
    pass_through (groups), per-node colorspace
  - full layer tree (depth-first, capped at 500 nodes): same full
    property set as active_node, plus tree depth and child_count
  - selection bounds (if any)
  - animation state: fps, current frame, clip range, playback range
  - grid config: visibility, snap, type, spacing, offset, subdivision
  - guides config: visibility, lock, snap, horizontal/vertical positions
  - all open documents: path, dimensions, colorspace, modified flag
  - active view: foreground/background colors (as normalized float
    components + colorspace model), current brush preset name, blending
    mode, pattern, gradient, brush size, opacity, flow, rotation,
    eraser mode, global alpha lock
  - canvas: zoom level, rotation, mirror, wrap-around, instant preview
  - selected nodes in active view
  - window: view count, per-view doc name and visibility

The eval round-trip is O(1) regardless of layer count. The layer tree is
capped at 500 nodes per document to keep the JSON size sane. Every field
is wrapped with `_safe(lambda: ..., None)` so a missing API on a different
Krita version returns None rather than aborting the whole snapshot.
`_safe` is injected into the eval namespace by the TCP server (server.py).
"""

from __future__ import annotations

import json
import os
import platform
import shutil
import socket
import subprocess
import time
from pathlib import Path
from typing import ClassVar

from ..core.adapters.base import Adapter, AdapterError
from ..core.schema import CanonicalState, Meta
from ..core.transports.krita_socket import KritaSocketClient, KritaSocketError

# Directory holding the shippable PyKrita helper plugin (sibling of this file).
_HELPER_SRC = Path(__file__).resolve().parent / "pykrita_helper"
_HELPER_LIB = "state_hooks_helper"


_SNAPSHOT_EXEC = r"""
import json as _json

_K = Krita.instance()
_d = _K.activeDocument()
_w = _K.activeWindow()
_v = _w.activeView() if _w else None

_result = {
    "ok": True,
    "errors": [],
    "app": {"version": _safe(lambda: _K.version(), None)},
    "active_document": None,
    "documents": [],
    "view": None,
    "window": None,
}

if _d is not None:
    _ad = {
        "name":          _safe(lambda: _d.name(), None),
        "file_path":     _safe(lambda: _d.fileName() or None, None),
        "width":         _safe(lambda: _d.width(), None),
        "height":        _safe(lambda: _d.height(), None),
        "x_resolution":  _safe(lambda: _d.xRes(), None),
        "y_resolution":  _safe(lambda: _d.yRes(), None),
        "resolution":    _safe(lambda: _d.resolution(), None),
        "modified":      _safe(lambda: _d.modified(), None),
        "color_model":   _safe(lambda: _d.colorModel(), None),
        "color_depth":   _safe(lambda: _d.colorDepth(), None),
        "color_profile": _safe(lambda: _d.colorProfile(), None),
        "x_offset":      _safe(lambda: _d.xOffset(), None),
        "y_offset":      _safe(lambda: _d.yOffset(), None),
        "background_color": _safe(lambda: (lambda c=_d.backgroundColor(): [c.red(), c.green(), c.blue(), c.alpha()])(), None),
    }

    _n = _safe(lambda: _d.activeNode(), None)
    if _n is not None:
        _ad["active_node"] = {
            "name":          _safe(lambda: _n.name(), None),
            "type":          _safe(lambda: _n.type(), None),
            "visible":       _safe(lambda: _n.visible(), None),
            "locked":        _safe(lambda: _n.locked(), None),
            "opacity":       _safe(lambda: _n.opacity(), None),
            "blending_mode": _safe(lambda: _n.blendingMode(), None),
            "alpha_locked":  _safe(lambda: _n.alphaLocked(), None),
            "inherit_alpha": _safe(lambda: _n.inheritAlpha(), None),
            "collapsed":     _safe(lambda: _n.collapsed(), None),
            "color_label":   _safe(lambda: _n.colorLabel(), None),
            "animated":      _safe(lambda: _n.animated(), None),
            "pass_through":  _safe(lambda: _n.passThroughMode() if hasattr(_n, "passThroughMode") else None, None),
            "color_model":   _safe(lambda: _n.colorModel(), None),
            "color_depth":   _safe(lambda: _n.colorDepth(), None),
            "child_count":   _safe(lambda: len(_n.childNodes()), None),
            "filter_name":   _safe(lambda: _n.filter().name() if _n.type() in ('filterlayer','filtermask') else None, None),
            "filter_config": _safe(lambda: _n.filter().configuration().properties() if _n.type() in ('filterlayer','filtermask') else None, None),
        }
    else:
        _ad["active_node"] = None

    _sel = _safe(lambda: _d.selection(), None)
    _ad["selection_bounds"] = None if _sel is None else _safe(lambda: {
        "x": _sel.x(), "y": _sel.y(), "width": _sel.width(), "height": _sel.height()
    }, None)

    _ad["animation"] = _safe(lambda: {
        "fps":            _d.framesPerSecond(),
        "current_frame":  _d.currentTime(),
        "start_frame":    _d.fullClipRangeStartTime(),
        "end_frame":      _d.fullClipRangeEndTime(),
        "playback_start": _d.playBackStartTime(),
        "playback_end":   _d.playBackEndTime(),
    }, None)

    _ad["grid"] = None  # gridConfig() segfaults Krita 5.3.x

    _gc = _safe(lambda: _d.guidesConfig(), None)
    _ad["guides"] = None if _gc is None else _safe(lambda: {
        "visible":    _gc.visible(),
        "locked":     _gc.locked(),
        "snap":       _gc.snap(),
        "horizontal": list(_gc.horizontalGuides()),
        "vertical":   list(_gc.verticalGuides()),
    }, None)

    _layers = []
    def _walk(_nodes, _depth):
        for _node in _nodes:
            if len(_layers) >= 500:
                break
            _layers.append({
                "name":          _safe(lambda nn=_node: nn.name(), None),
                "type":          _safe(lambda nn=_node: nn.type(), None),
                "visible":       _safe(lambda nn=_node: nn.visible(), None),
                "locked":        _safe(lambda nn=_node: nn.locked(), None),
                "opacity":       _safe(lambda nn=_node: nn.opacity(), None),
                "blending_mode": _safe(lambda nn=_node: nn.blendingMode(), None),
                "alpha_locked":  _safe(lambda nn=_node: nn.alphaLocked(), None),
                "inherit_alpha": _safe(lambda nn=_node: nn.inheritAlpha(), None),
                "collapsed":     _safe(lambda nn=_node: nn.collapsed(), None),
                "color_label":   _safe(lambda nn=_node: nn.colorLabel(), None),
                "animated":      _safe(lambda nn=_node: nn.animated(), None),
                "pass_through":  _safe(lambda nn=_node: nn.passThroughMode() if hasattr(nn, "passThroughMode") else None, None),
                "color_model":   _safe(lambda nn=_node: nn.colorModel(), None),
                "color_depth":   _safe(lambda nn=_node: nn.colorDepth(), None),
                "filter_name":   _safe(lambda nn=_node: nn.filter().name() if nn.type() in ('filterlayer','filtermask') else None, None),
                "filter_config": _safe(lambda nn=_node: nn.filter().configuration().properties() if nn.type() in ('filterlayer','filtermask') else None, None),
                "depth":         _depth,
                "child_count":   len(_node.childNodes()),
            })
            _children = _node.childNodes()
            if _children:
                _walk(_children, _depth + 1)
    _safe(lambda: _walk(_d.topLevelNodes(), 0), None)
    _ad["layers"] = _layers

    _result["active_document"] = _ad

_result["documents"] = _safe(lambda: [{
    "name":        _safe(lambda dd=_doc: dd.name(), None),
    "file_path":   _safe(lambda dd=_doc: dd.fileName() or None, None),
    "width":       _safe(lambda dd=_doc: dd.width(), None),
    "height":      _safe(lambda dd=_doc: dd.height(), None),
    "modified":    _safe(lambda dd=_doc: dd.modified(), None),
    "color_model": _safe(lambda dd=_doc: dd.colorModel(), None),
    "color_depth": _safe(lambda dd=_doc: dd.colorDepth(), None),
} for _doc in _K.documents()], [])

if _v is not None:
    _result["view"] = {
        "foreground_color":       _safe(lambda: (lambda c=_v.foregroundColor(): list(c.componentsOrdered()) if c else None)(), None),
        "background_color":       _safe(lambda: (lambda c=_v.backgroundColor(): list(c.componentsOrdered()) if c else None)(), None),
        "foreground_color_model": _safe(lambda: (lambda c=_v.foregroundColor(): c.colorModel() if c else None)(), None),
        "background_color_model": _safe(lambda: (lambda c=_v.backgroundColor(): c.colorModel() if c else None)(), None),
        "current_brush_preset_name": _safe(lambda: (lambda p=_v.currentBrushPreset(): p.name() if p else None)(), None),
        "current_blending_mode":  _safe(lambda: _v.currentBlendingMode(), None),
        "current_pattern_name":   _safe(lambda: (lambda p=_v.currentPattern(): p.name() if p else None)(), None),
        "current_gradient_name":  None,  # _v.currentGradient() segfaults Krita 5.3.x
        "brush_size":             _safe(lambda: _v.brushSize(), None),
        "painting_opacity":       _safe(lambda: _v.paintingOpacity(), None),
        "painting_flow":          _safe(lambda: _v.paintingFlow(), None),
        "brush_rotation":         _safe(lambda: _v.brushRotation(), None),
        "eraser_mode":            _safe(lambda: _v.eraserMode(), None),
        "global_alpha_lock":      _safe(lambda: _v.globalAlphaLock(), None),
        "canvas": _safe(lambda: (lambda _c=_v.canvas(): None if _c is None else {"zoom_level": _c.zoomLevel(), "rotation": _c.rotation(), "mirror": _c.mirror(), "wrap_around": _c.wrapAroundMode(), "instant_preview": _c.levelOfDetailMode()})(), None),
        "selected_nodes": _safe(lambda: [_sn.name() for _sn in (_v.selectedNodes() or [])], []),
    }

if _w is not None:
    _result["window"] = {
        "view_count": len(_w.views()),
        "views": _safe(lambda: [{
            "doc_name": _safe(lambda vv=_vw: _vw.document().name() if _vw.document() else None, None),
            "visible":  _safe(lambda vv=_vw: _vw.visible(), None),
        } for _vw in _w.views()], []),
    }

_SNAP_JSON = _json.dumps(_result, default=str)
"""


class KritaAdapter(Adapter):
    software: ClassVar[str] = "krita"

    def __init__(self, host: str = "127.0.0.1", port: int = 9335):
        self.host = host
        self.port = port
        self._client: KritaSocketClient | None = None

    # ── launch / install ──────────────────────────────────────────────────

    @staticmethod
    def _pykrita_dir() -> Path:
        """Krita's user pykrita resource directory (platform-specific)."""
        sysname = platform.system()
        if sysname == "Darwin":
            base = Path.home() / "Library" / "Application Support" / "krita"
        elif sysname == "Windows":
            base = Path(os.environ.get("APPDATA", Path.home())) / "krita"
        else:
            base = Path.home() / ".local" / "share" / "krita"
        return base / "pykrita"

    @staticmethod
    def _kritarc() -> Path:
        sysname = platform.system()
        if sysname == "Darwin":
            return Path.home() / "Library" / "Preferences" / "kritarc"
        if sysname == "Windows":
            return Path(os.environ.get("APPDATA", Path.home())) / "krita" / "kritarc"
        return Path.home() / ".config" / "kritarc"

    def install_helper(self) -> None:
        """Copy the helper plugin into Krita's pykrita dir and enable it.

        Idempotent: re-copies the package (so updates land) and ensures the
        `[python]` section of kritarc has `enable_state_hooks_helper=true`.
        Krita reads plugin enablement from kritarc at startup, so this must be
        in place BEFORE launch.
        """
        pk = self._pykrita_dir()
        pk.mkdir(parents=True, exist_ok=True)

        # 1. the package directory
        src_pkg = _HELPER_SRC / _HELPER_LIB
        dst_pkg = pk / _HELPER_LIB
        if src_pkg.is_dir():
            if dst_pkg.exists():
                shutil.rmtree(dst_pkg, ignore_errors=True)
            shutil.copytree(src_pkg, dst_pkg)
        # 2. the .desktop service file
        src_desktop = _HELPER_SRC / f"{_HELPER_LIB}.desktop"
        if src_desktop.is_file():
            shutil.copy2(src_desktop, pk / f"{_HELPER_LIB}.desktop")

        # 3. enable in kritarc
        self._enable_in_kritarc()

    def _enable_in_kritarc(self) -> None:
        rc = self._kritarc()
        rc.parent.mkdir(parents=True, exist_ok=True)
        key = f"enable_{_HELPER_LIB}"
        lines = rc.read_text(encoding="utf-8").splitlines() if rc.exists() else []

        # find [python] section bounds
        py_idx = next((i for i, l in enumerate(lines)
                       if l.strip() == "[python]"), None)
        if py_idx is None:
            if lines and lines[-1].strip():
                lines.append("")
            lines += ["[python]", f"{key}=true"]
        else:
            end = next((j for j in range(py_idx + 1, len(lines))
                        if lines[j].lstrip().startswith("[")), len(lines))
            existing = next((j for j in range(py_idx + 1, end)
                             if lines[j].split("=", 1)[0].strip() == key), None)
            if existing is None:
                lines.insert(end, f"{key}=true")
            else:
                lines[existing] = f"{key}=true"
        rc.write_text("\n".join(lines) + "\n", encoding="utf-8")

    def _is_port_open(self) -> bool:
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            s.settimeout(1)
            s.connect((self.host, self.port))
            s.close()
            return True
        except OSError:
            return False

    @staticmethod
    def _krita_bin() -> list[str]:
        """Return the launch argv prefix for Krita on this platform."""
        if platform.system() == "Darwin":
            app = Path("/Applications/krita.app/Contents/MacOS/krita")
            if app.exists():
                return [str(app)]
            return ["open", "-a", "krita", "--args"]
        return [shutil.which("krita") or "krita"]

    def launch_if_needed(self, source_file: str | None = None,
                         timeout: float = 45.0) -> None:
        """Ensure Krita is up with the helper TCP server listening.

        The helper extension auto-starts the server from `createActions` once
        Krita's scripting environment is ready, reading the port from
        `OS_GYM_KRITA_HOOK_PORT`. We install+enable the plugin, launch Krita
        (optionally opening the source file), then wait for the port.
        """
        if self._is_port_open():
            return

        self.install_helper()

        env = dict(os.environ)
        env["OS_GYM_KRITA_HOOK_PORT"] = str(self.port)

        cmd = list(self._krita_bin())
        cmd += ["--nosplash"]
        if source_file:
            cmd.append(str(Path(source_file).resolve()))
        try:
            subprocess.Popen(cmd, env=env,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except FileNotFoundError as e:
            raise AdapterError(
                f"krita binary not found ({cmd[0]!r}). Install Krita or put it "
                f"on PATH.") from e

        deadline = time.time() + timeout
        while time.time() < deadline:
            time.sleep(1)
            if self._is_port_open():
                time.sleep(0.5)
                return
        raise AdapterError(
            f"Krita helper TCP server not listening on {self.host}:{self.port} "
            f"after {timeout:.0f}s. Check that the 'OS-Gym State Hooks Helper' "
            f"plugin is enabled (Settings → Configure Krita → Python Plugin Manager)."
        )

    # ── lifecycle ─────────────────────────────────────────────────────────

    def connect(self) -> None:
        try:
            self._client = KritaSocketClient(host=self.host, port=self.port).connect()
        except KritaSocketError as e:
            raise AdapterError(str(e)) from e

    def execute(self, code: str, *, op: str = "exec") -> dict:
        """Run PyKrita code in the live interpreter.

        op="exec" (default) runs statements (mutations); op="eval" evaluates a
        single expression and returns its coerced value. Mirrors the GIMP
        adapter's `execute` contract: {"ok": bool, "result"|"error"}.
        """
        if self._client is None:
            return {"ok": False, "error": "not connected — call connect() first"}
        try:
            if op == "eval":
                return {"ok": True, "result": self._client.eval(code)}
            self._client.exec_(code)
            return {"ok": True, "result": None}
        except KritaSocketError as e:
            return {"ok": False, "error": str(e)}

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
            self._client.exec_(_SNAPSHOT_EXEC)
            payload_str = self._client.eval("_SNAP_JSON")
        except KritaSocketError as e:
            raise AdapterError(f"krita eval failed: {e}") from e
        if not isinstance(payload_str, str):
            raise AdapterError(
                f"krita helper returned non-string payload: {type(payload_str)}")
        try:
            payload = json.loads(payload_str)
        except json.JSONDecodeError as e:
            raise AdapterError(
                f"could not parse krita payload: {e}\nraw={payload_str[:300]}") from e
        if not payload.get("ok"):
            raise AdapterError(f"krita snapshot returned not-ok: {payload}")

        app = payload.get("app") or {}
        active_doc = payload.get("active_document")
        meta = Meta(
            software=self.software,
            app_version=app.get("version"),
            window_title=None,
            filename=(active_doc or {}).get("file_path"),
            modified=(active_doc or {}).get("modified"),
        )
        state = {
            "app":             app,
            "active_document": active_doc,
            "documents":       payload.get("documents") or [],
            "view":            payload.get("view"),
            "window":          payload.get("window"),
        }
        extra = {"probe_errors": payload.get("errors") or [],
                 "host": self.host, "port": self.port}
        return CanonicalState.new(self.software, meta=meta, state=state,
                                  raw=None, extra=extra)
