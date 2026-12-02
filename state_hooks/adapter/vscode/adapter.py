"""
Visual Studio Code (Microsoft) state adapter.

VS Code is an Electron app. Launch it with the CDP debug port:

    code --remote-debugging-port=9229

That exposes Chrome DevTools Protocol on its renderer process.
We read the workbench DOM directly — open editors, active file path,
workspace folders, terminal panes, git status, problems — because VS Code's
UI is a normal web app with stable `aria-label` / class / id hooks.

VS Code vs VSCodium:
    架构完全相同（Electron + CDP），端口约定不同：
    - VS Code:  port 9229（避开 VSCodium 的 9223）
    - VSCodium: port 9223

Launch path (macOS):
    /Applications/Visual Studio Code.app/Contents/Resources/app/bin/code
    或直接：code --remote-debugging-port=9229

State surfaces:
    DOM  — tabs, statusbar items, sidebar, activity bar, breadcrumbs
    vscode global — vscode.process.env.VSCODE_CWD (workspace root)
"""

from __future__ import annotations

import json
import os
import platform
import re
import shutil
import subprocess
import time
from typing import ClassVar


_VSCODE_BIN_MACOS = (
    "/Applications/Visual Studio Code.app/Contents/Resources/app/bin/code"
)
_VSCODE_BIN_LINUX = "code"


def _vscode_bin() -> str:
    if platform.system() == "Darwin":
        return _VSCODE_BIN_MACOS
    return shutil.which("code") or _VSCODE_BIN_LINUX


def _user_config_dir() -> str:
    if platform.system() == "Darwin":
        return os.path.expanduser("~/Library/Application Support/Code/User")
    return os.path.expanduser("~/.config/Code/User")


def _read_small_text(path: str, limit: int = 200_000) -> str | None:
    try:
        if not os.path.isfile(path) or os.path.getsize(path) > limit:
            return None
        with open(path, "r", encoding="utf-8") as handle:
            return handle.read()
    except (OSError, UnicodeError):
        return None


def _persistent_vscode_state() -> dict:
    """Task-neutral user settings, keybindings, and installed extensions."""
    config_dir = _user_config_dir()
    settings_path = os.path.join(config_dir, "settings.json")
    keybindings_path = os.path.join(config_dir, "keybindings.json")
    settings_text = _read_small_text(settings_path)
    keybindings_text = _read_small_text(keybindings_path)
    try:
        settings = json.loads(settings_text) if settings_text else {}
    except json.JSONDecodeError:
        settings = {}
    try:
        keybindings = json.loads(keybindings_text) if keybindings_text else []
    except json.JSONDecodeError:
        keybindings = []

    extension_dir = os.path.expanduser("~/.vscode/extensions")
    try:
        installed = sorted(
            name for name in os.listdir(extension_dir)
            if not name.startswith(".")
            and os.path.isdir(os.path.join(extension_dir, name))
        )
    except OSError:
        installed = []
    return {
        "vscode_settings": settings if isinstance(settings, dict) else {},
        "vscode_keybindings": keybindings if isinstance(keybindings, list) else [],
        "config_files": {
            "settings.json": settings_text,
            "keybindings.json": keybindings_text,
        },
        "installed_extensions": installed,
    }

from ..core.adapters.base import Adapter, AdapterError
from ..core.schema import CanonicalState, Meta
from ..core.transports.cdp import CDPClient, CDPError


# ── JavaScript probe ──────────────────────────────────────────────────────────

_PROBE_JS = r"""
(function() {
  var errors = [];
  function _safe(name, f, def) {
    try { return f(); }
    catch(e) { errors.push(name + ': ' + String(e)); return def; }
  }
  function text(el) { return el ? (el.textContent || '').trim() : null; }
  function byId(id)  { return document.getElementById(id); }

  // ── 1. TABS ────────────────────────────────────────────────────────────────
  // .tab-label[aria-label] = full path; tab itself carries dirty/active flags.
  var tabs = _safe('tabs', function() {
    var out = [];
    var els = document.querySelectorAll('.tabs-container .tab');
    for (var i = 0; i < els.length; i++) {
      var el = els[i];
      var label = el.querySelector('.tab-label');
      var name  = label ? (label.textContent || '').trim() : '';
      var path  = label ? (label.getAttribute('aria-label') || null) : null;
      // If path equals short name, there's no real path (Welcome, Settings…)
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
    for (var i = 0; i < tabs.length; i++) {
      if (tabs[i].active) return tabs[i];
    }
    return null;
  }, null);

  // ── 2. ACTIVE SIDEBAR VIEW ────────────────────────────────────────────────
  // VS Code 1.80+: view name is on inner <a aria-label>.
  var active_view = _safe('active_view', function() {
    var a = document.querySelector('.activitybar .action-item.checked a.action-label');
    if (!a) {
      var li = document.querySelector('.activitybar .action-item.checked');
      if (!li) return null;
      a = li;
    }
    var aria = a.getAttribute('aria-label') || '';
    // Strip shortcut suffix like " (Ctrl+Shift+E)"
    return aria.replace(/\s*\([^)]+\)\s*$/, '').trim() || null;
  }, null);

  // ── 3. WORKSPACE NAME ─────────────────────────────────────────────────────
  var workspace_name = _safe('ws_name', function() {
    var paneTitle = document.querySelector('.part.sidebar .pane .pane-header .title');
    if (paneTitle) {
      var t = (paneTitle.textContent || '').trim();
      if (t) return t;
    }
    var title = document.title || '';
    var sep   = title.indexOf(' — ') >= 0 ? ' — ' : ' - ';
    var parts = title.split(sep);
    return parts.length >= 2 ? parts[parts.length - 2] : null;
  }, null);

  // ── 4. WORKSPACE ROOT PATH ────────────────────────────────────────────────
  var workspace_root = _safe('ws_root', function() {
    return (typeof vscode !== 'undefined' &&
            vscode.process &&
            vscode.process.env &&
            vscode.process.env.VSCODE_CWD) || null;
  }, null);

  // ── 5. WORKSPACE FOLDERS (multi-root) ────────────────────────────────────
  var workspace_folders = _safe('ws_folders', function() {
    var out = [];
    document.querySelectorAll('.part.sidebar .pane').forEach(function(el) {
      var header = el.querySelector('.pane-header .title');
      if (!header) return;
      var t = (header.textContent || '').trim();
      // Only first level pane headers correspond to workspace folders
      if (t && t === t.toUpperCase()) {
        // VS Code shows folder names in ALL CAPS in Explorer pane headers
        // We collect the raw text; caller normalises case
      }
      if (t) out.push(t);
    });
    return out;
  }, []);

  // ── 6. CURSOR / SELECTION ─────────────────────────────────────────────────
  var cursor = _safe('cursor', function() {
    var e = byId('status.editor.selection');
    if (!e) return null;
    var raw = (e.textContent || '').trim();
    // "Ln 5, Col 3"  /  "Ln 5, Col 3 (12 selected)"  /  "2 selections (12 chars)"
    var lc   = raw.match(/Ln (\d+), Col (\d+)/);
    var sel  = raw.match(/\((\d+) selected\)/);
    var lines = raw.match(/(\d+) lines/);
    return {
      raw:            raw,
      line:           lc    ? parseInt(lc[1],   10) : null,
      col:            lc    ? parseInt(lc[2],   10) : null,
      chars_selected: sel   ? parseInt(sel[1],  10) : null,
      lines_selected: lines ? parseInt(lines[1],10) : null,
    };
  }, null);

  // ── 7. LANGUAGE / ENCODING / EOL / INDENTATION ───────────────────────────
  var language    = _safe('lang',   function() { var e = byId('status.editor.mode');        return e ? text(e) : null; }, null);
  var encoding    = _safe('enc',    function() { var e = byId('status.editor.encoding');    return e ? text(e) : null; }, null);
  var eol         = _safe('eol',    function() { var e = byId('status.editor.eol');         return e ? text(e) : null; }, null);
  var indentation = _safe('indent', function() { var e = byId('status.editor.indentation'); return e ? text(e) : null; }, null);

  // ── 8. GIT BRANCH ─────────────────────────────────────────────────────────
  // VS Code 1.80+ may use id "status.scm" or "status.scm.0".
  var git_branch = _safe('git', function() {
    var e = byId('status.scm') || byId('status.scm.0');
    if (!e) return null;
    var raw = (e.textContent || '').trim();
    if (!raw) {
      var aria = e.getAttribute('aria-label') || '';
      var m = aria.match(/- ([^,]+),/);
      raw = m ? m[1].trim() : '';
    }
    // Remove trailing asterisk (dirty indicator) and branch icons
    return raw.replace(/\*+$/, '').replace(/^[\s⎇`⌥]+/, '').trim() || null;
  }, null);

  // ── 9. PROBLEMS ───────────────────────────────────────────────────────────
  var problems = _safe('problems', function() {
    var e = byId('status.problems');
    if (!e) return null;
    var raw  = (e.textContent || '').trim();
    var aria = e.getAttribute('aria-label') || '';
    var nums = raw.match(/\d+/g) || [];
    return {
      text:     raw,
      aria:     aria,
      errors:   nums.length > 0 ? parseInt(nums[0], 10) : 0,
      warnings: nums.length > 1 ? parseInt(nums[1], 10) : 0,
    };
  }, null);

  // ── 10. WORKSPACE TRUST ───────────────────────────────────────────────────
  var workspace_trusted = _safe('ws_trust', function() {
    var e = byId('status.workspaceTrust');
    if (!e) return true;    // 缺失时说明是受信任状态
    return !(e.textContent || '').includes('Restricted');
  }, null);

  // ── 11. FULL STATUSBAR (flat dict, all items) ─────────────────────────────
  var statusbar = _safe('statusbar', function() {
    var by_id = {};
    document.querySelectorAll('.statusbar-item').forEach(function(el) {
      if (el.classList.contains('statusbar-item-label')) return;
      var key = el.id || el.getAttribute('aria-label') || null;
      if (key) by_id[key] = text(el);
    });
    return by_id;
  }, {});

  // ── 12. TERMINALS ─────────────────────────────────────────────────────────
  var terminal_info = _safe('terms', function() {
    // 每个终端实例有一个 .terminal-wrapper；比 .xterm 更可靠
    var wrappers = document.querySelectorAll('.terminal-wrapper');
    var count    = wrappers.length > 0
                    ? wrappers.length
                    : document.querySelectorAll('.xterm').length;
    // 尝试从 terminal tab 获取活动终端名称
    var active_name = null;
    var active_tab_el = document.querySelector(
      '.panel .tabs-container .tab.active .tab-label');
    if (active_tab_el) {
      active_name = (active_tab_el.textContent || '').trim() || null;
    }
    return { count: count, active_name: active_name };
  }, { count: 0, active_name: null });

  // ── 13. BREADCRUMBS ───────────────────────────────────────────────────────
  var breadcrumbs = _safe('breadcrumbs', function() {
    var items = [];
    document.querySelectorAll('.monaco-breadcrumb-item').forEach(function(el) {
      var t = (el.textContent || '').trim();
      if (t) items.push(t);
    });
    return items;
  }, []);

  // ── 14. SIDEBAR PANELS ────────────────────────────────────────────────────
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

  // ── 15. SIDEBAR / PANEL VISIBILITY ───────────────────────────────────────
  var sidebar_visible = _safe('sidebar_vis', function() {
    var sb = document.querySelector('.part.sidebar');
    if (!sb) return false;
    // 非 0 宽度 => 可见
    return sb.offsetWidth > 0;
  }, false);

  var panel_visible = _safe('panel_vis', function() {
    var p = document.querySelector('.part.panel');
    if (!p) return false;
    return p.offsetHeight > 0;
  }, false);

  // ── 16. ACTIVE PANEL TAB ─────────────────────────────────────────────────
  var active_panel = _safe('active_panel', function() {
    var el = document.querySelector('.part.panel .tabs-container .tab.active .tab-label');
    if (!el) return null;
    return (el.textContent || '').trim() || null;
  }, null);

  // ── 17. THEME ─────────────────────────────────────────────────────────────
  var theme = _safe('theme', function() {
    return document.body.getAttribute('data-vscode-theme-name') || null;
  }, null);

  // ── 18. APP VERSION ──────────────────────────────────────────────────────
  var app_version = _safe('app_version', function() {
    if (typeof vscode !== 'undefined' && vscode.version) return vscode.version;
    // 备用：从 title 或 window meta 取
    var meta = document.querySelector('meta[name="vs-code-version"]');
    return meta ? meta.getAttribute('content') : null;
  }, null);

  // ── 19. DOCUMENT TITLE ───────────────────────────────────────────────────
  var title = document.title || '';

  return {
    ok:                true,
    title:             title,
    workspace_name:    workspace_name,
    workspace_root:    workspace_root,
    workspace_folders: workspace_folders,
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
    terminal_info:     terminal_info,
    breadcrumbs:       breadcrumbs,
    sidebar_panels:    sidebar_panels,
    sidebar_visible:   sidebar_visible,
    panel_visible:     panel_visible,
    active_panel:      active_panel,
    theme:             theme,
    app_version:       app_version,
    statusbar:         statusbar,
    errors:            errors,
  };
})()
"""


# ── 辅助函数 ──────────────────────────────────────────────────────────────────

def _parse_indentation(raw: str | None) -> tuple[str, int]:
    """
    解析缩进字符串，例如 "Spaces: 4" → ("spaces", 4)，"Tab Size: 4" → ("tab", 4)。
    """
    if not raw:
        return ("unknown", 0)
    raw_lower = raw.lower()
    if "tab" in raw_lower:
        m = re.search(r"(\d+)", raw)
        return ("tab", int(m.group(1)) if m else 4)
    m = re.search(r"(\d+)", raw)
    return ("spaces", int(m.group(1)) if m else 2)


# ── Adapter 实现 ──────────────────────────────────────────────────────────────

class VSCodeAdapter(Adapter):
    """
    基于 DOM 的 VS Code（Microsoft 版）状态适配器。

    通过 Chrome DevTools Protocol 连接到 Electron 渲染进程，
    每次 snapshot() 执行一次 Runtime.evaluate 获取完整状态。

    Parameters
    ----------
    port : int
        CDP 端口，对应启动参数 --remote-debugging-port=<port>。
        默认 9229，避免与 VSCodium (9223) 冲突。
    """

    software: ClassVar[str] = "vscode"

    def __init__(self, port: int = 9229):
        self.port = port
        self._cdp: CDPClient | None = None

    # ── 生命周期 ──────────────────────────────────────────────────────────────

    def launch_if_needed(self, workspace: str | None = None) -> None:
        """Launch VS Code with CDP debug port if not already running."""
        from ..core.transports.cdp import CDPError
        try:
            CDPClient(port=self.port).connect().close()
            return   # already running
        except CDPError:
            pass
        cmd = [_vscode_bin(), f"--remote-debugging-port={self.port}",
               "--remote-allow-origins=*", "--no-sandbox"]
        if workspace:
            cmd.append(workspace)
        subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(20):
            time.sleep(1)
            try:
                CDPClient(port=self.port).connect().close()
                return
            except CDPError:
                pass
        raise AdapterError(f"VS Code CDP not available on port {self.port} after 20s")

    def connect(self) -> None:
        """连接 CDP。自动选择 VS Code 主渲染页面（排除 extension host）。"""
        def _is_main_page(p: dict) -> bool:
            url = p.get("url", "")
            title = p.get("title", "")
            # 排除 extension host 和空 about:blank
            if "extensionHost" in url or "extension-host" in url:
                return False
            if url == "about:blank" and not title:
                return False
            return True

        try:
            self._cdp = CDPClient(
                port=self.port,
                page_filter=_is_main_page,
                recv_timeout=15.0,
            ).connect()
        except CDPError as e:
            raise AdapterError(str(e)) from e

    def is_alive(self) -> bool:
        return self._cdp is not None and self._cdp.is_alive()

    def close(self) -> None:
        if self._cdp is not None:
            self._cdp.close()
            self._cdp = None

    # ── 快照 ──────────────────────────────────────────────────────────────────

    def snapshot(self) -> CanonicalState:
        if self._cdp is None:
            raise AdapterError("未连接 — 请先调用 connect()")

        try:
            payload = self._cdp.evaluate(_PROBE_JS, return_by_value=True)
        except CDPError as e:
            raise AdapterError(f"CDP 查询失败: {e}") from e

        if not payload or not payload.get("ok"):
            raise AdapterError(f"VS Code probe 返回异常: {payload}")

        title      = payload.get("title") or ""
        active_tab = payload.get("active_tab") or {}
        tabs       = payload.get("tabs") or []

        # ── Meta ──────────────────────────────────────────────────────────────
        meta = Meta(
            software="vscode",
            app_version=payload.get("app_version"),
            window_title=title,
            filename=active_tab.get("path"),
            modified=bool(active_tab.get("dirty")),
        )

        # ── 光标 / 选区 ───────────────────────────────────────────────────────
        cursor_raw = payload.get("cursor") or {}
        cursor = {
            "line":           cursor_raw.get("line"),
            "col":            cursor_raw.get("col"),
            "chars_selected": cursor_raw.get("chars_selected"),
            "lines_selected": cursor_raw.get("lines_selected"),
            "raw":            cursor_raw.get("raw"),
        }
        sel_text = None
        if cursor_raw.get("chars_selected"):
            sel_text = f"({cursor_raw['chars_selected']} chars)"

        # ── 缩进 ──────────────────────────────────────────────────────────────
        indent_type, indent_size = _parse_indentation(payload.get("indentation"))

        # ── 打开文件列表 ──────────────────────────────────────────────────────
        open_files = [
            {
                "path":     t.get("path"),
                "name":     t.get("name"),
                "modified": t.get("dirty", False),
                "pinned":   t.get("pinned", False),
            }
            for t in tabs
        ]

        # ── 问题 ──────────────────────────────────────────────────────────────
        prob = payload.get("problems") or {}
        error_count   = prob.get("errors",   0) or 0
        warning_count = prob.get("warnings", 0) or 0

        # ── 终端 ──────────────────────────────────────────────────────────────
        term_info = payload.get("terminal_info") or {}

        # ── 组装 state ────────────────────────────────────────────────────────
        state = {
            "workspace": {
                "root":    payload.get("workspace_root"),
                "folders": payload.get("workspace_folders") or [],
                "name":    payload.get("workspace_name"),
                "trusted": payload.get("workspace_trusted"),
                "title":   title,
            },
            "editors": {
                "count":           len(tabs),
                "active_file":     active_tab.get("path"),
                "active_language": payload.get("language"),
                "active_modified": bool(active_tab.get("dirty")),
                "open_files":      open_files,
                "cursor":          cursor,
                "selection":       None,          # DOM 层无法取到精确选区坐标
                "selected_text":   sel_text,
                "encoding":        payload.get("encoding"),
                "eol":             payload.get("eol"),
                "indent_type":     indent_type,
                "indent_size":     indent_size,
                "breadcrumbs":     payload.get("breadcrumbs") or [],
                # active_content 需要文件系统访问，DOM 层不可用；留 None
                "active_content":  None,
            },
            "git": {
                "branch":         payload.get("git_branch"),
                # DOM 层只能拿到分支名；staged/unstaged/ahead/behind 需要 vscode API
                # 若 CDP JS 沙箱支持 require('vscode')，可在 _PROBE_JS 里扩展
                "remote":         None,
                "staged_count":   None,
                "unstaged_count": None,
                "untracked_count":None,
                "ahead":          None,
                "behind":         None,
                "repo_root":      None,
            },
            "terminal": {
                "count":       term_info.get("count", 0),
                "active_name": term_info.get("active_name"),
                "active_cwd":  None,    # DOM 层不可用
            },
            "problems": {
                "error_count":   error_count,
                "warning_count": warning_count,
                "info_count":    0,
                "errors":        [],    # DOM 层只有总数，无法拿到列表
                "raw_text":      prob.get("text"),
            },
            "extensions": {
                # DOM 层无法枚举扩展；需要 vscode API 或 CLI
                "installed_count": None,
                "enabled":         [],
            },
            "ui": {
                "sidebar_visible": payload.get("sidebar_visible", False),
                "panel_visible":   payload.get("panel_visible", False),
                "sidebar_view":    payload.get("active_view"),
                "active_panel":    payload.get("active_panel"),
                "zoom_level":      None,    # devicePixelRatio 非等价概念
                "theme":           payload.get("theme"),
                "icon_theme":      None,
                "sidebar_panels":  payload.get("sidebar_panels") or [],
            },
            "app": {
                "version":          payload.get("app_version"),
                "platform":         None,
                "node_version":     None,
                "electron_version": None,
                "commit":           None,
            },
            # 状态栏原始字典（全量调试用）
            "statusbar": payload.get("statusbar") or {},
        }

        # Unlike the synthesis-only pipeline, the runtime per-step runner calls
        # Adapter.snapshot() directly.  Persistent state therefore belongs in
        # the adapter itself; otherwise settings/extension tasks disappear at
        # rollout time even though synthesis fixtures contained those fields.
        persistent = _persistent_vscode_state()
        state["vscode_settings"] = persistent["vscode_settings"]
        state["vscode_keybindings"] = persistent["vscode_keybindings"]
        state["vscode_config_files"] = persistent["config_files"]
        state["extensions"]["installed"] = persistent["installed_extensions"]
        state["extensions"]["installed_count"] = len(
            persistent["installed_extensions"]
        )

        extra = {
            "probe_errors":  payload.get("errors") or [],
            "raw_tabs":      tabs,
        }

        return CanonicalState.new("vscode", meta=meta, state=state,
                                  raw=None, extra=extra)
