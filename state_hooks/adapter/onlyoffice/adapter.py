"""
OnlyOffice Desktop adapter.

OnlyOffice Desktop embeds Chromium (CEF) and exposes CDP on port 9226.
The application hosts multiple page targets:

  • Home screen  — login/index.html (always present, shows recent files)
  • Editor tabs  — editors/.../index.html?doctype=word|cell|slide
                    (one per open document)

Two probes per snapshot:

  1. Home page probe (always runs):
       - AscDesktopEditor methods: engine version, file-system flags, crypto mode
       - recent_files: controller.recent.check_list values (paths of recent docs)

  2. Active editor probe (runs when at least one editor tab is present):
       - URL params: doctype, title, username, lang, ui_theme
       - AscDesktopEditor: is_local_file, is_read_only, is_local_file_saved,
         open_changes_count
       - window.editor (inside frameEditor iframe): doc_name, doc_type,
         can_undo, can_redo, can_save, track_revisions, view_rulers,
         sections_count, selected_text, display_mode_review, locale,
         is_offline, is_final, is_rtl, is_compat_mode

Both probes use `_safe(name, fn, default)` so a partial failure in any
field never crashes the snapshot.

No canonical save serializer is available without writing to disk, so raw=None.

Known gaps:
- Zoom percentage (OnlyOffice does not expose zoom level via CDP JS API)
- Spell-check results (async callback-based, not synchronously readable)
- Active cell / cursor position in spreadsheets (editor=undefined when
  test files are malformed; robust sheets would expose asc_GetActiveSheetIndex)
- Clipboard contents
- Plugin state
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import zipfile
from typing import ClassVar
from urllib.request import urlopen
from xml.etree import ElementTree as ET

from ..core.adapters.base import Adapter, AdapterError
from ..core.schema import CanonicalState, Meta, Raw
from ..core.transports.cdp import CDPClient, CDPError


# ── Background-save injection ────────────────────────────────────────────────
#
# OnlyOffice's recovery system writes incremental change records but not a
# readable snapshot during editing. This JS, injected via CDP into the editor
# page at connect() time, installs a silent setInterval that calls
# editor.asc_Save(false) every BG_SAVE_INTERVAL_MS milliseconds whenever the
# document has unsaved changes. The save goes to the original file on disk so
# snapshot() can read actual current content without any user interaction.

BG_SAVE_INTERVAL_MS = 5000   # 5 seconds; tune as needed

_INSTALL_BG_SAVE_JS = f"""
(function() {{
  function _install() {{
    var frame = document.querySelector('iframe[name="frameEditor"]');
    if (!frame || !frame.contentWindow) return false;
    var ed = frame.contentWindow.editor;
    if (!ed || typeof ed.asc_Save !== 'function') return false;
    if (window.__oo_bg_save_timer) clearInterval(window.__oo_bg_save_timer);
    window.__oo_bg_save_timer = setInterval(function() {{
      try {{
        var e = document.querySelector('iframe[name="frameEditor"]').contentWindow.editor;
        if (e && e.asc_isDocumentCanSave && e.asc_isDocumentCanSave()) {{
          e.asc_Save(false);
          window.__oo_bg_save_ts = Date.now();
        }}
      }} catch(_) {{}}
    }}, {BG_SAVE_INTERVAL_MS});
    window.__oo_bg_save_ts = null;
    return true;
  }}
  if (_install()) return 'installed';
  // editor not loaded yet — retry for up to 10s
  var _n = 0;
  var _t = setInterval(function() {{
    if (_install() || ++_n > 20) clearInterval(_t);
  }}, 500);
  return 'pending';
}})()
"""


# ── JS probe executed on the HOME screen page ─────────────────────────────────

_HOME_PROBE_JS = r"""
(function() {
  var errors = [];
  function _safe(name, fn, def) {
    try { return fn(); } catch(e) { errors.push(name + ': ' + e); return def; }
  }
  var ade = window.AscDesktopEditor;
  if (!ade) return { ok: false, error: 'AscDesktopEditor not found', errors: errors };

  var recentFiles = _safe('recentFiles', function() {
    var ctrl = window.app && window.app.controller && window.app.controller.recent;
    var cl = ctrl && ctrl.check_list;
    if (!cl) return [];
    return Object.values(cl)
      .filter(function(v) { return typeof v === 'string' && v.length > 0; })
      .map(function(path) {
        var name = path.split('/').pop();
        var ext = name.indexOf('.') !== -1 ? name.split('.').pop().toLowerCase() : '';
        return { path: path, name: name, ext: ext };
      });
  }, []);

  return {
    ok: true,
    app: {
      engine_version:   _safe('engineVersion',  function(){ return ade.getEngineVersion(); }, null),
      support_macroses: _safe('macros',          function(){ return ade.isSupportMacroses(); }, null),
      support_plugins:  _safe('plugins',         function(){ return ade.isSupportPlugins(); }, null),
      crypto_mode:      _safe('cryptoMode',      function(){ return ade.GetCryptoMode(); }, 0),
    },
    window_title: document.title || null,
    recent_files: recentFiles,
    errors: errors
  };
})()
"""


# ── JS probe executed on an EDITOR page (doctype=word|cell|slide) ─────────────

_EDITOR_PROBE_JS = r"""
(function() {
  var errors = [];
  function _safe(name, fn, def) {
    try { return fn(); } catch(e) { errors.push(name + ': ' + e); return def; }
  }

  var ade = window.AscDesktopEditor;

  // URL params carry doctype, title, username, lang, etc.
  var params = {};
  window.location.search.slice(1).split('&').forEach(function(p) {
    var kv = p.split('=');
    params[decodeURIComponent(kv[0])] = decodeURIComponent(kv.slice(1).join('='));
  });

  // App-level state (AscDesktopEditor lives in the outer page too)
  var appState = {
    is_local_file:       _safe('isLocal',     function(){ return ade.IsLocalFile(); }, null),
    is_read_only:        _safe('isReadOnly',   function(){ return ade.IsNativeViewer(); }, false),
    is_local_file_saved: _safe('isSaved',      function(){ return ade.LocalFileGetSaved(); }, null),
    local_file_path:     _safe('localPath',    function(){
      var p = ade.LocalFileGetSourcePath();
      return (typeof p === 'string' && p.length > 0) ? p : null;
    }, null),
    open_changes_count:    _safe('changesCount', function(){ return ade.LocalFileGetOpenChangesCount(); }, 0),
    current_changes_index: _safe('changesIndex', function(){ return ade.LocalFileGetCurrentChangesIndex(); }, 0),
  };

  // Editor state lives inside the frameEditor iframe
  var editorState = null;
  var frame = document.querySelector('iframe[name="frameEditor"]');
  if (frame) {
    var win = frame.contentWindow;
    // frameTitle: "<filename> - ONLYOFFICE" — most reliable filename source
    var frameTitle = _safe('frameTitle', function(){
      return (win.document && win.document.title) || null;
    }, null);

    var ed = win && win.editor;  // undefined in spreadsheets with bad files
    if (ed) {
      // revisions_stack_size: grows with every edit — the most reliable
      // real-time indicator of content change when can_undo is already true.
      var revisionsStack = _safe('revisionsStack', function(){
        var s = ed.asc_GetRevisionsChangesStack ? ed.asc_GetRevisionsChangesStack() : null;
        return s ? s.length : 0;
      }, 0);

      // core_props: document metadata (modified timestamp from file metadata)
      var coreProps = _safe('coreProps', function(){
        var p = ed.asc_getCoreProps ? ed.asc_getCoreProps() : null;
        if (!p) return null;
        return {
          title:    p.asc_getTitle    ? p.asc_getTitle()    : null,
          creator:  p.asc_getCreator  ? p.asc_getCreator()  : null,
          modified: p.asc_getModified ? p.asc_getModified() : null,
          subject:  p.asc_getSubject  ? p.asc_getSubject()  : null,
        };
      }, null);

      // page_size: reflects layout changes
      var pageSize = _safe('pageSize', function(){
        var ps = ed.asc_getPageSize ? ed.asc_getPageSize() : null;
        return ps ? { w: ps.asc_getWidth(), h: ps.asc_getHeight() } : null;
      }, null);

      // forms data: for form-based documents
      var formsData = _safe('formsData', function(){
        var fd = ed.asc_GetAllFormsData ? ed.asc_GetAllFormsData() : null;
        if (!fd || !fd.length) return [];
        return fd.map(function(f){ return { key: f.asc_getKey ? f.asc_getKey() : null, value: f.asc_getValue ? f.asc_getValue() : null }; });
      }, []);

      editorState = {
        doc_name:            _safe('docName',       function(){ return ed.asc_getDocumentName(); }, null),
        doc_type:            _safe('docType',        function(){ return ed.DocumentType; }, null),
        can_undo:            _safe('canUndo',        function(){ return ed.asc_getCanUndo(); }, false),
        can_redo:            _safe('canRedo',        function(){ return ed.asc_getCanRedo(); }, false),
        can_save:            _safe('canSave',        function(){ return ed.asc_isDocumentCanSave(); }, false),
        locale:              _safe('locale',         function(){ return ed.asc_getLocale(); }, null),
        track_revisions:     _safe('trackRevisions', function(){ return ed.asc_IsTrackRevisions(); }, false),
        display_mode_review: _safe('displayMode',    function(){ return ed.asc_GetDisplayModeInReview(); }, 0),
        view_rulers:         _safe('viewRulers',     function(){ return ed.asc_GetViewRulers(); }, null),
        is_offline:          _safe('isOffline',      function(){ return ed.asc_isOffline(); }, null),
        is_final:            _safe('isFinal',        function(){ return ed.asc_isFinal(); }, false),
        is_rtl:              _safe('isRtl',          function(){ return ed.asc_isRtlTextDirection(); }, false),
        is_compat_mode:      _safe('compatMode',     function(){ return ed.asc_isCompatibilityMode(); }, null),
        sections_count:      _safe('sections',       function(){ return ed.asc_GetSectionsCount(); }, null),
        selected_text:       _safe('selectedText',   function(){ return ed.asc_GetSelectedText() || ''; }, ''),
        frame_title:         frameTitle,
        revisions_stack_size: revisionsStack,
        core_props:          coreProps,
        page_size:           pageSize,
        forms_data:          formsData,
      };
    } else {
      // No editor instance yet (e.g. spreadsheet still loading or malformed file)
      editorState = { frame_title: frameTitle };
    }
  }

  return {
    ok: true,
    url_params:  params,
    app:         appState,
    editor:      editorState,
    window_title: document.title || null,
    errors: errors
  };
})()
"""


def _doctype_to_name(doctype: str | None) -> str:
    _map = {"word": "writer", "cell": "spreadsheet", "slide": "presentation", "pdf": "pdf"}
    return _map.get(doctype or "", doctype or "unknown")


# ── File-content extraction ──────────────────────────────────────────────────

_OO_APP_SUPPORT = os.path.expanduser(
    "~/Library/Application Support/asc.onlyoffice.ONLYOFFICE")

_NS = {
    "w":  "http://schemas.openxmlformats.org/wordprocessingml/2006/main",
    "ss": "http://schemas.openxmlformats.org/spreadsheetml/2006/main",
    "p":  "http://schemas.openxmlformats.org/presentationml/2006/main",
    "a":  "http://schemas.openxmlformats.org/drawingml/2006/main",
}


def _recents_path_for_title(title: str | None) -> str | None:
    """Look up the file path from recents.xml by matching document title."""
    if not title:
        return None
    recents_xml = os.path.join(_OO_APP_SUPPORT, "recents.xml")
    if not os.path.exists(recents_xml):
        return None
    try:
        root = ET.parse(recents_xml).getroot()
        for f in root.findall("file"):
            path = f.get("path", "")
            name = os.path.basename(path)
            # Match against bare title or title with extension stripped
            if name == title or os.path.splitext(name)[0] == title or title in name:
                return path if os.path.exists(path) else None
    except Exception:
        return None
    return None


def _read_docx_content(path: str) -> dict:
    """Extract text, comments, and metadata from a .docx/.xlsx/.pptx file."""
    result: dict = {
        "text": None, "text_hash": None,
        "comments": [], "comment_count": 0,
        "tracked_inserts": 0, "tracked_deletes": 0,
        "mtime": None, "size": None,
    }
    try:
        stat = os.stat(path)
        result["mtime"] = stat.st_mtime
        result["size"]  = stat.st_size
    except OSError:
        return result

    ext = os.path.splitext(path)[1].lower()
    try:
        with zipfile.ZipFile(path) as z:
            names = z.namelist()

            # ── Word document text ──
            if "word/document.xml" in names:
                doc_xml = z.read("word/document.xml")
                root = ET.fromstring(doc_xml)
                texts = [t.text or "" for t in root.iter(f'{{{_NS["w"]}}}t')]
                full_text = "".join(texts)
                result["text"] = full_text[:8000]   # cap at 8KB
                result["text_hash"] = hashlib.md5(full_text.encode()).hexdigest()

                # tracked changes
                result["tracked_inserts"] = len(root.findall(f'.//{{{_NS["w"]}}}ins'))
                result["tracked_deletes"] = len(root.findall(f'.//{{{_NS["w"]}}}del'))

            # ── Spreadsheet shared strings ──
            elif "xl/sharedStrings.xml" in names:
                ss_xml = z.read("xl/sharedStrings.xml")
                root = ET.fromstring(ss_xml)
                texts = [t.text or "" for t in root.iter(f'{{{_NS["ss"]}}}t')]
                full_text = " ".join(t for t in texts if t.strip())
                result["text"] = full_text[:8000]
                result["text_hash"] = hashlib.md5(full_text.encode()).hexdigest()

            # ── Presentation slide texts ──
            elif any(n.startswith("ppt/slides/slide") for n in names):
                texts = []
                for n in sorted(n for n in names if n.startswith("ppt/slides/slide") and n.endswith(".xml")):
                    root = ET.fromstring(z.read(n))
                    texts.extend(t.text or "" for t in root.iter(f'{{{_NS["a"]}}}t'))
                full_text = "".join(texts)
                result["text"] = full_text[:8000]
                result["text_hash"] = hashlib.md5(full_text.encode()).hexdigest()

            # ── Comments ──
            for comments_path in ("word/comments.xml", "xl/comments1.xml"):
                if comments_path in names:
                    cr = ET.fromstring(z.read(comments_path))
                    for c in cr.findall(f'.//{{{_NS["w"]}}}comment'):
                        author = c.get(f'{{{_NS["w"]}}}author', "")
                        date   = c.get(f'{{{_NS["w"]}}}date', "")
                        ctexts = [t.text or "" for t in c.iter(f'{{{_NS["w"]}}}t')]
                        result["comments"].append({
                            "author": author, "date": date,
                            "text": "".join(ctexts),
                        })
                    result["comment_count"] = len(result["comments"])
                    break

    except (zipfile.BadZipFile, ET.ParseError, KeyError):
        pass

    return result


class OnlyOfficeAdapter(Adapter):
    """State adapter for OnlyOffice Desktop (CEF/CDP on port 9226).

    OnlyOffice Desktop exposes two layers of state:
      - Home screen page: recent files list, app-level capabilities
      - Per-document editor pages: document type, edit/undo state, track-changes

    This adapter always connects to the home screen page for app-level state
    and, if any editor tabs are open, additionally probes the first editor tab
    for document-level state.
    """

    software: ClassVar[str] = "onlyoffice"

    def __init__(self, port: int = 9226):
        self.port = port
        self._home_cdp: CDPClient | None = None
        self._editor_cdp: CDPClient | None = None

    # ── lifecycle ──────────────────────────────────────────────────────────────

    def connect(self) -> None:
        try:
            self._home_cdp = CDPClient(
                port=self.port,
                page_filter=lambda t: "login" in t.get("url", "") or
                                      "index.html" in t.get("url", ""),
            ).connect()
        except CDPError as e:
            raise AdapterError(f"CDP connect (home page) failed: {e}") from e
        self._refresh_editor_cdp()

    def _refresh_editor_cdp(self) -> None:
        """Connect/reconnect to an editor tab and inject the background-save timer."""
        try:
            cdp = CDPClient(
                port=self.port,
                page_filter=lambda t: (
                    "editors" in t.get("url", "") and
                    any(f"doctype={dt}" in t.get("url", "")
                        for dt in ("word", "cell", "slide", "pdf"))
                ),
            ).connect()
            if self._editor_cdp is not None:
                try:
                    self._editor_cdp.close()
                except Exception:
                    pass
            self._editor_cdp = cdp
            # Inject background-save timer so snapshot() can read live file content
            try:
                cdp.evaluate(_INSTALL_BG_SAVE_JS, return_by_value=True)
            except CDPError:
                pass
        except CDPError:
            self._editor_cdp = None

    def is_alive(self) -> bool:
        return self._home_cdp is not None and self._home_cdp.is_alive()

    def close(self) -> None:
        for cdp in (self._home_cdp, self._editor_cdp):
            if cdp is not None:
                try:
                    cdp.close()
                except Exception:
                    pass
        self._home_cdp = None
        self._editor_cdp = None

    # ── snapshot ───────────────────────────────────────────────────────────────

    def snapshot(self) -> CanonicalState:
        if self._home_cdp is None:
            raise AdapterError("not connected — call connect() first")

        try:
            home_payload = self._home_cdp.evaluate(_HOME_PROBE_JS, return_by_value=True)
        except CDPError as e:
            raise AdapterError(f"home page CDP probe failed: {e}") from e

        if not home_payload or not home_payload.get("ok"):
            raise AdapterError(f"OnlyOffice home probe failed: {home_payload}")

        # Try refreshing editor connection on each snapshot so the adapter
        # picks up newly-opened documents without requiring reconnect().
        self._refresh_editor_cdp()

        editor_payload: dict | None = None
        if self._editor_cdp is not None:
            try:
                editor_payload = self._editor_cdp.evaluate(
                    _EDITOR_PROBE_JS, return_by_value=True
                )
            except CDPError:
                # Editor tab may have closed or reloaded; silently skip.
                editor_payload = None
                self._editor_cdp = None

        probe_errors: list[str] = list(home_payload.get("errors") or [])

        # ── parse home payload ──
        app_raw = home_payload.get("app") or {}
        recent_files = home_payload.get("recent_files") or []

        # ── parse editor payload ──
        url_params: dict = {}
        editor_app: dict = {}
        editor_doc: dict | None = None

        if editor_payload and editor_payload.get("ok"):
            probe_errors.extend(editor_payload.get("errors") or [])
            url_params = editor_payload.get("url_params") or {}
            editor_app = editor_payload.get("app") or {}
            editor_doc = editor_payload.get("editor")  # may be None or {}

        # ── build tab list from CDP JSON ──────────────────────────────────────
        tabs = _list_tabs(self.port)

        # ── compute metadata ──
        doctype = url_params.get("doctype")
        title = url_params.get("title")
        is_modified = (
            editor_app.get("open_changes_count", 0) > 0
            if editor_payload else None
        )

        # ── file content (read from disk after background save) ───────────────
        # The background-save timer injected at connect() silently calls
        # asc_Save() every BG_SAVE_INTERVAL_MS ms. After the first save fires,
        # the original file on disk reflects the current in-memory content.
        file_path = _recents_path_for_title(title)
        file_content = _read_docx_content(file_path) if file_path else {
            "text": None, "text_hash": None, "comments": [], "comment_count": 0,
            "tracked_inserts": 0, "tracked_deletes": 0, "mtime": None, "size": None,
        }

        meta = Meta(
            software=self.software,
            app_version=str(app_raw.get("engine_version") or ""),
            window_title=home_payload.get("window_title"),
            filename=title,
            modified=is_modified,
        )

        # ── build state namespaces ──
        state = {
            "app": {
                "engine_version":   app_raw.get("engine_version"),
                "support_macroses": app_raw.get("support_macroses"),
                "support_plugins":  app_raw.get("support_plugins"),
                "crypto_mode":      app_raw.get("crypto_mode"),
                # from editor app state when a doc is open
                "is_local_file":       editor_app.get("is_local_file"),
                "is_read_only":        editor_app.get("is_read_only"),
                "is_local_file_saved": editor_app.get("is_local_file_saved"),
                "local_file_path":     editor_app.get("local_file_path"),
                "open_changes_count":  editor_app.get("open_changes_count", 0),
                "current_changes_index": editor_app.get("current_changes_index", 0),
            },
            "document": {
                # doctype from URL: "word" | "cell" | "slide" | "pdf" | None
                "doctype":      doctype,
                "doctype_name": _doctype_to_name(doctype),
                "title":        title,
                "lang":         url_params.get("lang"),
                "username":     url_params.get("username"),
                "ui_theme":     url_params.get("ui_theme"),
                # from editor object
                "doc_name":     (editor_doc or {}).get("doc_name"),
                "doc_type_code": (editor_doc or {}).get("doc_type"),
                "frame_title":  (editor_doc or {}).get("frame_title"),
                "sections_count": (editor_doc or {}).get("sections_count"),
                "is_compat_mode": (editor_doc or {}).get("is_compat_mode"),
            },
            "editor": {
                "can_undo":            (editor_doc or {}).get("can_undo", False),
                "can_redo":            (editor_doc or {}).get("can_redo", False),
                "can_save":            (editor_doc or {}).get("can_save", False),
                "track_revisions":     (editor_doc or {}).get("track_revisions", False),
                "display_mode_review": (editor_doc or {}).get("display_mode_review", 0),
                "view_rulers":         (editor_doc or {}).get("view_rulers"),
                "selected_text":       (editor_doc or {}).get("selected_text", ""),
                "locale":              (editor_doc or {}).get("locale"),
                "is_offline":          (editor_doc or {}).get("is_offline"),
                "is_final":            (editor_doc or {}).get("is_final", False),
                "is_rtl":              (editor_doc or {}).get("is_rtl", False),
                "is_available":        editor_doc is not None and editor_doc.get("doc_name") is not None,
                # Grows with every edit — best real-time change indicator
                "revisions_stack_size": (editor_doc or {}).get("revisions_stack_size", 0),
                "core_props":          (editor_doc or {}).get("core_props"),
                "page_size":           (editor_doc or {}).get("page_size"),
                "forms_data":          (editor_doc or {}).get("forms_data", []),
            },
            # file_content: populated after the background-save timer fires
            # (within BG_SAVE_INTERVAL_MS ms of the first unsaved edit).
            # text is capped at 8KB; text_hash is MD5 of full content.
            "file_content": {
                "file_path":       file_path,
                "text":            file_content.get("text"),
                "text_hash":       file_content.get("text_hash"),
                "comment_count":   file_content.get("comment_count", 0),
                "comments":        file_content.get("comments", []),
                "tracked_inserts": file_content.get("tracked_inserts", 0),
                "tracked_deletes": file_content.get("tracked_deletes", 0),
                "file_mtime":      file_content.get("mtime"),
                "file_size":       file_content.get("size"),
            },
            "tabs": tabs,
            "recent_files": recent_files,
        }

        return CanonicalState.new(
            self.software,
            meta=meta,
            state=state,
            raw=None,
            extra={
                "probe_errors": probe_errors,
                "port": self.port,
                "file_path": file_path,
                "bg_save_interval_ms": BG_SAVE_INTERVAL_MS,
            },
        )


def _list_tabs(port: int) -> list[dict]:
    """Fetch page tabs from CDP HTTP endpoint. Returns empty list on failure."""
    try:
        with urlopen(f"http://127.0.0.1:{port}/json", timeout=3) as r:
            raw_tabs = json.loads(r.read())
        result = []
        for t in raw_tabs:
            if t.get("type") != "page":
                continue
            url = t.get("url", "")
            params: dict = {}
            if "?" in url:
                for part in url.split("?", 1)[1].split("&"):
                    if "=" in part:
                        k, v = part.split("=", 1)
                        from urllib.parse import unquote
                        params[unquote(k)] = unquote(v)
            result.append({
                "id":      t.get("id", ""),
                "title":   t.get("title", ""),
                "url":     url,
                "doctype": params.get("doctype"),
                "doc_title": params.get("title"),
                "is_editor": "editors" in url and "doctype" in url,
            })
        return result
    except Exception:
        return []
