"""
VS Code / VSCodium adapter.

VS Code is an Electron app. Launch it with

    code --remote-debugging-port=9223
    codium --remote-debugging-port=9223

That exposes the Chrome DevTools Protocol on its renderer process.
From inside the renderer we read the workbench DOM directly — open
editors, active file path, workspace folders, terminal panes, status-bar
text — because VS Code's UI is a normal web app whose DOM uses stable
`aria-label` / class hooks.

We intentionally do **not** depend on the proprietary `vscode://`
namespace or a third-party WebSocket helper extension: the DOM-based
probe works on a stock install and survives extension churn.

State surfaces:
- `document.title`               → "<file> — <workspace> — Visual Studio Code"
- `.tab-label[aria-label]`       → open editor tab full path
- `.tab.active`                  → active editor, dirty flag
- `.statusbar-item#status.*`     → cursor, language, encoding, EOL, indent,
                                   git branch, problems, workspace trust
- `.activitybar .action-item.checked a`  → active sidebar view
- `.part.sidebar .pane-header .title`    → sidebar panel names / workspace name
- `.terminal-wrapper`            → terminal instance count
- `.xterm`                       → terminal pane presence
- `.monaco-breadcrumb-item`      → current file path breadcrumb segments
- `vscode.process.env`           → workspace root path (VSCODE_CWD)
"""

from __future__ import annotations

import os
import re
from typing import ClassVar

from ..core.adapters.base import Adapter, AdapterError
from ..core.schema import CanonicalState, Meta
from ..core.transports.cdp import CDPClient, CDPError


# ── JavaScript probe ──────────────────────────────────────────────────────────

_PROBE_JS = r"""
(function() {
  var errors = [];
  function _safe(name, f, def) { try { return f(); } catch(e) { errors.push(name + ': ' + e); return def; } }
  function text(el) { return el ? (el.textContent || '').trim() : null; }
  function byId(id) { return document.getElementById(id); }

  // ── 1. TABS ──────────────────────────────────────────────────────────────
  // .tab-label text = short filename; .tab-label[aria-label] = full path
  // If the two are equal it's a special tab (Welcome, Settings) with no path.
  var tabs = _safe('tabs', function() {
    var out = [];
    var els = document.querySelectorAll('.tabs-container .tab');
    for (var i = 0; i < els.length; i++) {
      var el = els[i];
      var label = el.querySelector('.tab-label');
      var name = label ? (label.textContent || '').trim() : '';
      var path = label ? (label.getAttribute('aria-label') || null) : null;
      // If path equals name the label has no path info; null it out
      if (path === name) path = null;
      out.push({
        name:   name,
        path:   path,
        dirty:  el.classList.contains('dirty'),
        pinned: el.classList.contains('pinned'),
        active: el.classList.contains('active'),
      });
    }
    return out;
  }, []);

  var active_tab = _safe('active_tab', function() {
    for (var i = 0; i < tabs.length; i++) if (tabs[i].active) return tabs[i];
    return null;
  }, null);

  // ── 2. ACTIVE VIEW ───────────────────────────────────────────────────────
  // VS Code 1.80+ places the view name on the inner <a aria-label> not the
  // parent <li>, so we look at the <a> element and strip the "(shortcut)" suffix.
  var active_view = _safe('active_view', function() {
    var a = document.querySelector('.activitybar .action-item.checked a.action-label');
    if (!a) {
      // Fallback: try any checked action-item's aria-label
      var li = document.querySelector('.activitybar .action-item.checked');
      if (!li) return null;
      a = li;
    }
    var aria = a.getAttribute('aria-label') || '';
    return aria.replace(/\s*\([^)]+\)\s*$/, '').trim() || null;
  }, null);

  // ── 3. WORKSPACE NAME ────────────────────────────────────────────────────
  // The first expanded pane header in the sidebar = root folder/workspace name.
  // Falls back to parsing document.title.
  var workspace_name = _safe('ws_name', function() {
    var paneTitle = document.querySelector('.part.sidebar .pane .pane-header .title');
    if (paneTitle) {
      var t = (paneTitle.textContent || '').trim();
      if (t) return t;
    }
    var title = document.title || '';
    var sep = title.indexOf(' — ') >= 0 ? ' — ' : ' - ';
    var parts = title.split(sep);
    return parts.length >= 2 ? parts[parts.length - 2] : null;
  }, null);

  // ── 4. WORKSPACE ROOT PATH ───────────────────────────────────────────────
  var workspace_root = _safe('ws_root', function() {
    return (vscode && vscode.process && vscode.process.env &&
            vscode.process.env.VSCODE_CWD) || null;
  }, null);

  // ── 5. CURSOR / SELECTION ────────────────────────────────────────────────
  var cursor = _safe('cursor', function() {
    var e = byId('status.editor.selection');
    if (!e) return null;
    var raw = (e.textContent || '').trim();
    // "Ln 5, Col 3" / "Ln 5, Col 3 (12 selected)" / "2 selections (12 chars)"
    var lc  = raw.match(/Ln (\d+), Col (\d+)/);
    var sel = raw.match(/\((\d+) selected\)/);
    var lines = raw.match(/(\d+) lines/);
    return {
      raw:            raw,
      line:           lc    ? parseInt(lc[1], 10)  : null,
      col:            lc    ? parseInt(lc[2], 10)  : null,
      chars_selected: sel   ? parseInt(sel[1], 10) : null,
      lines_selected: lines ? parseInt(lines[1], 10) : null,
    };
  }, null);

  // ── 6. LANGUAGE / ENCODING / EOL / INDENTATION ──────────────────────────
  var language    = _safe('lang',   function() { var e = byId('status.editor.mode');        return e ? text(e) : null; }, null);
  var encoding    = _safe('enc',    function() { var e = byId('status.editor.encoding');    return e ? text(e) : null; }, null);
  var eol         = _safe('eol',    function() { var e = byId('status.editor.eol');         return e ? text(e) : null; }, null);
  var indentation = _safe('indent', function() { var e = byId('status.editor.indentation'); return e ? text(e) : null; }, null);

  // ── 7. GIT BRANCH ────────────────────────────────────────────────────────
  // The SCM status item is present when the git extension is active and the
  // workspace is trusted. VS Code 1.80+ may use id "status.scm.0" instead of
  // "status.scm", so we try both.
  var git_branch = _safe('git', function() {
    // Try the original id first, then the indexed variant (.0)
    var e = byId('status.scm') || byId('status.scm.0');
    if (!e) return null;
    // The text content is the branch name, e.g. "main" or "main*".
    var raw = (e.textContent || '').trim();
    if (!raw) {
      // Some builds put the branch only in aria-label: "… - main, Checkout..."
      var aria = e.getAttribute('aria-label') || '';
      var m = aria.match(/- ([^,]+),/);
      raw = m ? m[1].trim() : '';
    }
    // Remove trailing asterisk (indicates uncommitted changes) and branch icons
    return raw.replace(/\*+$/, '').replace(/^[\s⎇`⌥]+/, '').trim() || null;
  }, null);

  // ── 8. PROBLEMS ──────────────────────────────────────────────────────────
  var problems = _safe('problems', function() {
    var e = byId('status.problems');
    if (!e) return null;
    var raw = (e.textContent || '').trim();
    var aria = e.getAttribute('aria-label') || '';
    var nums = raw.match(/\d+/g) || [];
    return {
      text:     raw,
      aria:     aria,
      errors:   nums.length > 0 ? parseInt(nums[0], 10) : 0,
      warnings: nums.length > 1 ? parseInt(nums[1], 10) : 0,
    };
  }, null);

  // ── 9. WORKSPACE TRUST ───────────────────────────────────────────────────
  var workspace_trusted = _safe('ws_trust', function() {
    var e = byId('status.workspaceTrust');
    if (!e) return true;   // absent when trusted
    return !(e.textContent || '').includes('Restricted');
  }, null);

  // ── 10. STATUS BAR (full flat dict) ─────────────────────────────────────
  var statusbar = _safe('statusbar', function() {
    var by_id = {};
    document.querySelectorAll('.statusbar-item').forEach(function(el) {
      if (el.classList.contains('statusbar-item-label')) return;
      var key = el.id || el.getAttribute('aria-label') || null;
      if (key) by_id[key] = text(el);
    });
    return by_id;
  }, {});

  // ── 11. TERMINALS ────────────────────────────────────────────────────────
  // .terminal-wrapper count is more accurate than .xterm (one wrapper per instance).
  var terminal_count = _safe('terms', function() {
    var wrappers = document.querySelectorAll('.terminal-wrapper').length;
    return wrappers > 0 ? wrappers : document.querySelectorAll('.xterm').length;
  }, 0);

  // ── 12. BREADCRUMBS ──────────────────────────────────────────────────────
  var breadcrumbs = _safe('breadcrumbs', function() {
    var items = [];
    document.querySelectorAll('.monaco-breadcrumb-item').forEach(function(el) {
      var t = (el.textContent || '').trim();
      if (t) items.push(t);
    });
    return items;
  }, []);

  // ── 13. SIDEBAR PANELS ───────────────────────────────────────────────────
  var sidebar_panels = _safe('sidebar_panels', function() {
    var panels = [];
    document.querySelectorAll('.part.sidebar .pane').forEach(function(el) {
      var header = el.querySelector('.pane-header');
      if (!header) return;
      var t = (header.textContent || '').trim();
      if (t) panels.push({
        name:     t,
        expanded: el.classList.contains('expanded'),
      });
    });
    return panels;
  }, []);

  // ── 14. TITLE ────────────────────────────────────────────────────────────
  var title = document.title || '';

  return {
    ok: true,
    title:             title,
    workspace_name:    workspace_name,
    workspace_root:    workspace_root,
    workspace_trusted: workspace_trusted,
    tabs:              tabs,
    active_tab:        active_tab,
    active_view:       active_view,
    cursor:            cursor,
    language:          language,
    encoding:          encoding,
    eol:               eol,
    indentation:       indentation,
    git_branch:        git_branch,
    problems:          problems,
    terminal_count:    terminal_count,
    breadcrumbs:       breadcrumbs,
    sidebar_panels:    sidebar_panels,
    statusbar:         statusbar,
    errors:            errors,
  };
})()
"""


class VSCodiumAdapter(Adapter):
    """
    DOM-based state adapter for VS Code / VSCodium.

    Connects to an Electron renderer exposed on *port* (default 9223) via the
    Chrome DevTools Protocol and runs a single `Runtime.evaluate` per snapshot.

    Parameters
    ----------
    port : int
        CDP port opened with `--remote-debugging-port=<port>`.
    variant : str
        ``"vscodium"`` by default; set to ``"vscode"`` when targeting the
        proprietary Microsoft build.
    """

    software: ClassVar[str] = "vscodium"

    def __init__(self, port: int = 9223, *, variant: str = "vscodium"):
        self.port = port
        self.variant = variant
        self._cdp: CDPClient | None = None

    # ── lifecycle ─────────────────────────────────────────────────────────

    def connect(self) -> None:
        try:
            self._cdp = CDPClient(port=self.port).connect()
        except CDPError as e:
            raise AdapterError(str(e)) from e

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
            payload = self._cdp.evaluate(_PROBE_JS, return_by_value=True)
        except CDPError as e:
            raise AdapterError(f"CDP query failed: {e}") from e
        if not payload or not payload.get("ok"):
            raise AdapterError(f"vscode probe failed: {payload}")

        title = payload.get("title") or ""
        active = payload.get("active_tab") or {}

        meta = Meta(
            software=self.variant,
            app_version=None,
            window_title=title,
            filename=active.get("path"),
            modified=bool(active.get("dirty")),
        )

        # ── cursor / selection ──────────────────────────────────────────
        cursor_raw = payload.get("cursor") or {}
        cursor_line = cursor_raw.get("line")
        cursor_col  = cursor_raw.get("col")
        selection_str = cursor_raw.get("raw")  # e.g. "Ln 1, Col 1"

        # ── problems breakdown ──────────────────────────────────────────
        prob = payload.get("problems") or {}

        state = {
            "workspace": {
                "name":    payload.get("workspace_name"),
                "root":    payload.get("workspace_root"),
                "title":   title,
                "trusted": payload.get("workspace_trusted"),
            },
            "editors": {
                "tabs":   payload.get("tabs") or [],
                "active": active if active else None,
                # Convenience fields from the active editor
                "language":    payload.get("language"),
                "encoding":    payload.get("encoding"),
                "eol":         payload.get("eol"),
                "indentation": payload.get("indentation"),
                "cursor": {
                    "raw":            cursor_raw.get("raw"),
                    "line":           cursor_line,
                    "col":            cursor_col,
                    "chars_selected": cursor_raw.get("chars_selected"),
                    "lines_selected": cursor_raw.get("lines_selected"),
                },
                "breadcrumbs": payload.get("breadcrumbs") or [],
            },
            "sidebar": {
                "active_view": payload.get("active_view"),
                "panels":      payload.get("sidebar_panels") or [],
            },
            "terminals": {
                "count": payload.get("terminal_count") or 0,
            },
            "git": {
                "branch": payload.get("git_branch"),
            },
            "problems": {
                "text":     prob.get("text"),
                "errors":   prob.get("errors", 0),
                "warnings": prob.get("warnings", 0),
            },
            "statusbar": payload.get("statusbar") or {},
        }

        extra = {"probe_errors": payload.get("errors") or []}
        return CanonicalState.new(self.variant, meta=meta, state=state,
                                  raw=None, extra=extra)
