"""
JupyterLab adapter — two-layer state extraction:

  Layer 1  CDP (Electron --remote-debugging-port)
               → UI state: active tab, open tabs, sidebar, panel mode
               → optional; only when cdp_port is provided
  Layer 2  Jupyter Server REST API (http://127.0.0.1:<dynamic_port>)
               → server state: kernels, sessions, contents, workspaces

JupyterLab Desktop is an Electron app. Launching with
  --remote-debugging-port=9225 --remote-allow-origins='*'
enables CDP on port 9225. The embedded jupyter server starts on a random
port discoverable from process args (ServerApp.port=...).

Auth: pass the token from ServerApp.token process arg, or None when
the server runs tokenless.
"""

from __future__ import annotations

import json
import urllib.parse
from typing import ClassVar

from ..core.adapters.base import Adapter, AdapterError
from ..core.schema import CanonicalState, Meta
from ..core.transports.http_json import HttpJsonClient, HttpJsonError


DEFAULT_BASE_URL = "http://127.0.0.1:8888"

# JS probe injected via CDP to read JupyterLab UI state from window.jupyterapp
_UI_PROBE_JS = """
(function() {
  try {
    var app = window.jupyterapp;
    if (!app) return JSON.stringify({ok: false, error: "jupyterapp not ready"});
    var shell = app.shell;
    var cur   = shell ? shell.currentWidget : null;

    // Active widget in the main area
    var active_tab = null;
    if (cur && cur.title) {
      active_tab = {
        label:   cur.title.label   || null,
        caption: cur.title.caption || null,
        id:      cur.id            || null
      };
    }

    // All open widgets in the main area
    var open_tabs = [];
    try {
      var it = shell.widgets('main'), w;
      while ((w = it.next()) !== undefined) {
        open_tabs.push({
          label:     w.title ? w.title.label : null,
          id:        w.id,
          is_active: w === cur
        });
      }
    } catch(e) {}

    // Left sidebar current widget id
    var left_widget = null;
    try { left_widget = shell.leftCollapsed ? null
          : (shell.currentWidget && shell.currentWidget.id); } catch(e) {}

    return JSON.stringify({
      ok:            true,
      active_tab:    active_tab,
      open_tabs:     open_tabs,
      left_collapsed: shell ? !!shell.leftCollapsed  : null,
      right_collapsed:shell ? !!shell.rightCollapsed : null,
      mode:          shell ? shell.mode : null
    });
  } catch(e) {
    return JSON.stringify({ok: false, error: String(e)});
  }
})()
"""


class JupyterLabAdapter(Adapter):
    software: ClassVar[str] = "jupyterlab"

    def __init__(self, base_url: str = DEFAULT_BASE_URL,
                 token: str | None = None, *,
                 cdp_port: int | None = None,
                 list_root_contents: bool = True,
                 workspace_names: list[str] | None = None,
                 read_notebooks: bool = True,
                 max_notebooks: int = 20,
                 max_cells: int = 200):
        """
        Args:
          base_url:  where the Jupyter Server is reachable.
          token:     ServerApp.token value, or None when tokenless.
          cdp_port:  Electron CDP port (--remote-debugging-port); None = skip UI layer.
          list_root_contents: when False, skip directory listing (cheaper).
          workspace_names: workspaces to fetch. None = auto-discover.
          read_notebooks: pull per-cell content for the .ipynb files found in
            the root listing + open sessions (the document model most tasks
            actually mutate). Set False to keep snapshots lean.
          max_notebooks: cap on how many notebooks to fetch content for.
          max_cells: per-notebook cap on cells summarized.
        """
        self.base_url = base_url.rstrip("/")
        self.token = token
        self.cdp_port = cdp_port
        self.list_root_contents = list_root_contents
        self.workspace_names = workspace_names
        self.read_notebooks = read_notebooks
        self.max_notebooks = max_notebooks
        self.max_cells = max_cells
        self._client: HttpJsonClient | None = None
        self._cdp = None

    # ── lifecycle ─────────────────────────────────────────────────────────

    def connect(self) -> None:
        # Layer 1: CDP (optional)
        if self.cdp_port is not None:
            try:
                from ..core.transports.cdp import CDPClient
                self._cdp = CDPClient(port=self.cdp_port).connect()
            except Exception as e:
                self._cdp = None   # degrade gracefully

        # Layer 2: REST
        try:
            self._client = HttpJsonClient(
                self.base_url, token=self.token,
                token_header="Authorization", token_scheme="token",
            ).connect()
            self._client.get("/api/status")
        except HttpJsonError as e:
            raise AdapterError(f"jupyter server not reachable: {e}") from e

    def is_alive(self) -> bool:
        if self._client is None:
            return False
        try:
            self._client.get("/api/status")
            return True
        except HttpJsonError:
            return False

    def close(self) -> None:
        if self._cdp is not None:
            try: self._cdp.close()
            except Exception: pass
            self._cdp = None
        if self._client is not None:
            self._client.close()
            self._client = None

    # ── snapshot ──────────────────────────────────────────────────────────

    def snapshot(self) -> CanonicalState:
        if self._client is None:
            raise AdapterError("not connected — call connect() first")
        c = self._client
        probe_errors: list[str] = []

        def _safe(name: str, fn, default):
            try:
                return fn()
            except HttpJsonError as e:
                probe_errors.append(f"{name}: {e}")
                return default

        status    = _safe("status",    lambda: c.get("/api/status"),    {}) or {}
        sessions  = _safe("sessions",  lambda: c.get("/api/sessions"),  []) or []
        kernels   = _safe("kernels",   lambda: c.get("/api/kernels"),   []) or []
        terminals = _safe("terminals", lambda: c.get("/api/terminals"), []) or []
        kspec     = _safe("kernelspec", lambda: c.get("/api/kernelspecs"), {}) or {}

        contents_root = (
            _safe("contents_root",
                  lambda: c.get("/api/contents", params={"content": "1"}),
                  None)
            if self.list_root_contents else None
        )

        # Discover workspace names if not provided
        ws_names = list(self.workspace_names or [])
        if not ws_names:
            ws_names = ["default"]
            if contents_root and isinstance(contents_root.get("content"), list):
                for f in contents_root["content"]:
                    if (f.get("name") or "").endswith(".jupyterlab-workspace"):
                        ws_names.append(f["name"].rsplit(".", 1)[0])
        workspaces = {}
        for n in ws_names:
            url = "/api/workspaces/" + urllib.parse.quote(n, safe="")
            ws = _safe(f"workspace[{n}]", lambda u=url: c.get(u), None)
            if ws:
                workspaces[n] = ws

        server_info = {
            "version":       status.get("version"),
            "started":       status.get("started"),
            "last_activity": status.get("last_activity"),
            "connections":   status.get("connections"),
            "kernels_count": status.get("kernels"),
            "url":           self.base_url,
        }

        kernel_summary = [
            {
                "id":               k.get("id"),
                "name":             k.get("name"),
                "execution_state":  k.get("execution_state"),
                "connections":      k.get("connections"),
                "last_activity":    k.get("last_activity"),
            }
            for k in kernels
        ]
        session_summary = [
            {
                "id":           s.get("id"),
                "name":         s.get("name"),
                "path":         s.get("path"),
                "type":         s.get("type"),
                "kernel_id":    (s.get("kernel") or {}).get("id"),
                "kernel_name":  (s.get("kernel") or {}).get("name"),
                "kernel_state": (s.get("kernel") or {}).get("execution_state"),
            }
            for s in sessions
        ]
        terminal_summary = [
            {"name": t.get("name"), "last_activity": t.get("last_activity")}
            for t in terminals
        ]

        contents_summary = self._summarize_contents(contents_root)
        kernelspecs = list((kspec.get("kernelspecs") or {}).keys())

        # Per-notebook cell content — the document model tasks actually edit.
        # Pull .ipynb paths from the root listing AND the open sessions, then
        # fetch each via /api/contents/<path>?content=1.
        notebooks: dict = {}
        if self.read_notebooks:
            nb_paths: list[str] = []
            for e in contents_summary.get("entries", []):
                if e.get("type") == "notebook" and e.get("path"):
                    nb_paths.append(e["path"])
            for s in session_summary:
                p = s.get("path")
                if p and p.endswith(".ipynb") and p not in nb_paths:
                    nb_paths.append(p)
            for path in nb_paths[: self.max_notebooks]:
                url = "/api/contents/" + urllib.parse.quote(path, safe="/")
                doc = _safe(f"notebook[{path}]",
                            lambda u=url: c.get(u, params={"content": "1"}),
                            None)
                if doc:
                    notebooks[path] = self._summarize_notebook(doc, self.max_cells)

        # Layer 1: CDP UI state (only when cdp_port was provided)
        ui: dict = {}
        if self._cdp is not None:
            try:
                raw = self._cdp.evaluate(_UI_PROBE_JS, return_by_value=True)
                parsed = json.loads(raw) if isinstance(raw, str) else (raw or {})
                if parsed.get("ok"):
                    ui = {
                        "active_tab":      parsed.get("active_tab"),
                        "open_tabs":       parsed.get("open_tabs", []),
                        "left_collapsed":  parsed.get("left_collapsed"),
                        "right_collapsed": parsed.get("right_collapsed"),
                        "mode":            parsed.get("mode"),
                    }
                else:
                    probe_errors.append(f"cdp_ui: {parsed.get('error')}")
            except Exception as e:
                probe_errors.append(f"cdp_ui: {e}")

        meta = Meta(
            software=self.software,
            app_version=status.get("version"),
            window_title=(ui.get("active_tab") or {}).get("label"),
            filename=None,
            modified=None,
        )
        state = {
            "server":      server_info,
            "ui":          ui,
            "contents":    contents_summary,
            "notebooks":   notebooks,
            "sessions":    session_summary,
            "kernels":     kernel_summary,
            "terminals":   terminal_summary,
            "kernelspecs": {"names": kernelspecs, "default": kspec.get("default")},
            "workspaces":  workspaces,
        }
        extra = {"probe_errors": probe_errors, "base_url": self.base_url,
                 "cdp_port": self.cdp_port}
        return CanonicalState.new(self.software, meta=meta, state=state,
                                  raw=None, extra=extra)

    # ── helpers ───────────────────────────────────────────────────────────

    @staticmethod
    def _summarize_notebook(doc: dict, max_cells: int) -> dict:
        """Reduce a /api/contents notebook document to a per-cell summary.

        Captures the fields tasks operate on: cell type, source text, the
        execution_count (was-it-run / in what order), and a compact output
        summary (type + any text/error payload) — without dumping large image
        blobs. nbformat + the recorded kernelspec round out the document.
        """
        content = doc.get("content") or {}
        raw_cells = content.get("cells") or []
        cells = []
        for cell in raw_cells[:max_cells]:
            src = cell.get("source")
            if isinstance(src, list):
                src = "".join(src)
            ctype = cell.get("cell_type")
            meta = cell.get("metadata") or {}
            rec = {
                "cell_type":       ctype,
                "source":          src,
                "execution_count": cell.get("execution_count"),
                "tags":            meta.get("tags") or [],
            }
            if ctype == "code":
                rec["outputs"] = [
                    JupyterLabAdapter._summarize_output(o)
                    for o in (cell.get("outputs") or [])
                ]
            cells.append(rec)
        meta = content.get("metadata") or {}
        return {
            "path":          doc.get("path"),
            "name":          doc.get("name"),
            "last_modified": doc.get("last_modified"),
            "nbformat":      content.get("nbformat"),
            "kernelspec":    (meta.get("kernelspec") or {}).get("name"),
            "language":      (meta.get("language_info") or {}).get("name"),
            "cell_count":    len(raw_cells),
            "cells":         cells,
        }

    @staticmethod
    def _summarize_output(out: dict) -> dict:
        """Compact one notebook cell output — keep text/errors, drop image blobs."""
        otype = out.get("output_type")
        rec: dict = {"output_type": otype}
        if otype == "stream":
            txt = out.get("text")
            rec["name"] = out.get("name")
            rec["text"] = "".join(txt) if isinstance(txt, list) else txt
        elif otype in ("execute_result", "display_data"):
            data = out.get("data") or {}
            rec["mime_types"] = sorted(data.keys())
            plain = data.get("text/plain")
            if plain is not None:
                rec["text_plain"] = "".join(plain) if isinstance(plain, list) else plain
        elif otype == "error":
            rec["ename"] = out.get("ename")
            rec["evalue"] = out.get("evalue")
        return rec

    @staticmethod
    def _summarize_contents(root: dict | None) -> dict:
        if not root or not isinstance(root, dict):
            return {"path": None, "entries": []}
        entries = []
        for f in (root.get("content") or []):
            entries.append({
                "name":          f.get("name"),
                "path":          f.get("path"),
                "type":          f.get("type"),
                "size":          f.get("size"),
                "last_modified": f.get("last_modified"),
                "mimetype":      f.get("mimetype"),
            })
        return {
            "path":          root.get("path"),
            "type":          root.get("type"),
            "last_modified": root.get("last_modified"),
            "entries":       entries,
        }
