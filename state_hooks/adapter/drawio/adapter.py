"""
drawio adapter.

Launches against drawio-desktop started with `--remote-debugging-port=9222`.
Two data sources per snapshot:

  1. getFileData(true, ..., uncompressed=true) — the multi-page XML drawio
     would write to a .drawio file. This is the canonical persistent state and
     covers every cell field that survives save/load. Parsed by parser.py.

  2. A small JS query that returns volatile/UI state not represented in the
     saved XML: selection, view scale/translate, active page id, dirty flag,
     undo/redo depth, editing mode, etc.

Both results are merged into one CanonicalState.

The adapter knows nothing about specific tasks; evaluators consume the result.
"""

from __future__ import annotations

from typing import ClassVar

from ..core.adapters.base import Adapter, AdapterError
from ..core.schema import CanonicalState, Meta, Raw
from ..core.transports.cdp import CDPClient, CDPError
from . import parser as drawio_parser


# JS that picks the editorUi handle drawio-desktop exposes. The sandbox wrapper
# (`sb.editorUi`) is used by the macOS/Linux desktop builds; some builds expose
# `window.editorUi` directly. We probe both.
_EDITOR_UI_EXPR = (
    "(typeof sb !== 'undefined' && sb.editorUi) ? sb.editorUi : "
    "(typeof window !== 'undefined' && window.editorUi) ? window.editorUi : null"
)


# Volatile-state query. Returns a JSON-serializable plain object. Errors inside
# the IIFE are caught and reported in the `errors` field rather than propagating
# as a CDP exception, so a snapshot stays useful even when one field fails.
_VOLATILE_JS = r"""
(function() {
  var errors = [];
  function _safe(name, f, def) { try { return f(); } catch(e) { errors.push(name + ': ' + e); return def; } }

  var ui = """ + _EDITOR_UI_EXPR + r""";
  if (!ui) return { ok: false, error: 'editorUi not found' };

  var graph  = ui.editor && ui.editor.graph;
  var view   = graph && graph.view;
  var file   = ui.getCurrentFile && ui.getCurrentFile();

  // Multi-page XML — try the rich signature first, fall back to the minimal one.
  var xml = null;
  try {
    xml = ui.getFileData(true, null, null, null, true, false, null, null, null, true);
  } catch (e1) {
    try { xml = ui.getFileData(true); } catch (e2) { errors.push('getFileData: ' + e2); }
  }

  return {
    ok: true,
    xml: xml,
    app: {
      version:       _safe('version', function(){ return (typeof EditorUi !== 'undefined' && EditorUi.VERSION) || null; }, null),
      window_title:  _safe('title',   function(){ return document.title || null; }, null),
    },
    file: {
      filename: _safe('filename', function(){ return file && file.getTitle && file.getTitle(); }, null),
      // drawio-desktop only flips `currentFile.modified` on save; `editor.modified`
      // is the older, graph-level flag and is NOT reset by save. Title-bar's `*`
      // is driven by file.isModified(). Prefer the file flag; fall back to the
      // editor flag only when no file is loaded (Untitled new doc).
      modified: _safe('modified', function() {
        if (file) {
          if (typeof file.isModified === 'function') return !!file.isModified();
          if ('modified' in file) return !!file.modified;
        }
        return !!(ui.editor && ui.editor.modified);
      }, null),
      read_only: _safe('readonly', function(){ return !!(file && file.isEditable && !file.isEditable()); }, null),
    },
    pages: _safe('pages', function() {
      if (!ui.pages) return null;
      return ui.pages.map(function(p) { return { id: p.getId(), name: p.getName() }; });
    }, null),
    active_page: _safe('active_page', function() {
      return ui.currentPage ? ui.currentPage.getId() : null;
    }, null),
    selection: _safe('selection', function() {
      if (!graph) return [];
      return graph.getSelectionCells().map(function(c){ return c.id; });
    }, []),
    view: _safe('view', function() {
      if (!view) return null;
      return {
        scale:        view.scale,
        translate_x:  view.translate ? view.translate.x : null,
        translate_y:  view.translate ? view.translate.y : null,
        grid_enabled: !!(graph && graph.gridEnabled),
        page_visible: !!(graph && graph.pageVisible),
      };
    }, null),
    editing: _safe('editing', function() {
      if (!graph || !graph.cellEditor) return { active: false, cell_id: null };
      return {
        active:  !!graph.cellEditor.editingCell,
        cell_id: graph.cellEditor.editingCell ? graph.cellEditor.editingCell.id : null
      };
    }, null),
    undo: _safe('undo', function() {
      var mgr = ui.editor && ui.editor.undoManager;
      if (!mgr) return null;
      return { undo_count: (mgr.history || []).length, index: mgr.indexOfNextAdd };
    }, null),
    dark_mode: _safe('dark_mode', function() {
      return !!(ui.isDarkMode && ui.isDarkMode());
    }, null),
    errors: errors
  };
})()
"""


class DrawioAdapter(Adapter):
    software: ClassVar[str] = "drawio"
    raw_format: ClassVar[str] = "drawio-mxfile-xml"

    def __init__(self, port: int = 9222):
        self.port = port
        self._cdp: CDPClient | None = None

    # ── lifecycle ─────────────────────────────────────────────────────────

    def connect(self) -> None:
        self._cdp = CDPClient(port=self.port).connect()

    def is_alive(self) -> bool:
        return self._cdp is not None and self._cdp.is_alive()

    def close(self) -> None:
        if self._cdp is not None:
            self._cdp.close()
            self._cdp = None

    # ── snapshot ──────────────────────────────────────────────────────────

    def snapshot(self) -> CanonicalState:
        if self._cdp is None:
            raise AdapterError("not connected — call connect() first")

        try:
            payload = self._cdp.evaluate(_VOLATILE_JS, return_by_value=True)
        except CDPError as e:
            raise AdapterError(f"CDP query failed: {e}") from e

        if not payload or not payload.get("ok"):
            raise AdapterError(f"drawio probe failed: {payload}")

        xml: str | None = payload.get("xml")
        doc = drawio_parser.parse_drawio_xml(xml) if xml else drawio_parser.DrawioDocument()

        # ── meta ──
        app_info = payload.get("app") or {}
        file_info = payload.get("file") or {}
        meta = Meta(
            software=self.software,
            app_version=app_info.get("version"),
            window_title=app_info.get("window_title"),
            filename=file_info.get("filename"),
            modified=file_info.get("modified"),
        )

        # ── state ──
        state = {
            "document": drawio_parser.doc_to_dict(doc),
            "ui": {
                "active_page": payload.get("active_page"),
                "pages": payload.get("pages") or [],
                "selection": payload.get("selection") or [],
                "editing": payload.get("editing") or {"active": False, "cell_id": None},
                "view": payload.get("view"),
                "dark_mode": payload.get("dark_mode"),
            },
            "file": {
                "read_only": file_info.get("read_only"),
            },
            "undo": payload.get("undo"),
        }

        raw = Raw(format=self.raw_format, data=xml) if xml else None
        extra = {"probe_errors": payload.get("errors") or []}

        return CanonicalState.new(self.software, meta=meta, state=state, raw=raw, extra=extra)

    # ── convenience ───────────────────────────────────────────────────────

    def parsed_document(self) -> drawio_parser.DrawioDocument:
        """Snapshot, returning only the parsed document for evaluators that
        prefer to traverse the dataclass tree instead of the dict view."""
        snap = self.snapshot()
        if snap.raw is None:
            return drawio_parser.DrawioDocument()
        return drawio_parser.parse_drawio_xml(snap.raw.data)
