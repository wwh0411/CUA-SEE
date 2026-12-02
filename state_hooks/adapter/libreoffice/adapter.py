"""
LibreOffice adapter — macro-based HTTP bridge.

Architecture:
  1. Adapter installs helper_macro.py into LibreOffice's user Python scripts dir.
  2. Adapter triggers that macro in the running LO instance via:
       soffice "macro:///state_hook_helper.state_hook_helper.start_server"
  3. The macro opens an HTTP server (port 2017) INSIDE LibreOffice's Python env.
  4. snapshot() calls GET http://127.0.0.1:2017/state → full JSON state.

Why this approach:
  LibreOffice's Python runtime (LibreOfficePython) is code-signed with macOS
  Hardened Runtime and cannot be exec'd from external processes. The macro runs
  INSIDE LibreOffice's Python, so it has full UNO access without any exec.
  Content is read directly from memory — no file writes, zero latency on content.

Launch LibreOffice (any document type):
  open -a LibreOffice /path/to/file.odt

Connect hint must be raised in connect() for the user to then run the macro once.
"""

from __future__ import annotations

import json
import os
import platform
import shutil
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, ClassVar

from ..core.adapters.base import Adapter, AdapterError
from ..core.schema import CanonicalState, Meta


_HELPER_PORT = 2017
_HELPER_SCRIPT_NAME = "state_hook_helper.py"
_TIMEOUT = 120.0

# macOS / Linux user scripts path
def _user_scripts_dir() -> Path:
    if platform.system() == "Darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    return base / "LibreOffice" / "4" / "user" / "Scripts" / "python"

# Python macro URL (NOT the Basic macro:/// format — that only works for .bas modules)
_MACRO_ENTRY = "vnd.sun.star.script:state_hook_helper.py$start_server?language=Python&location=user"
_LO_BIN_MACOS = "/Applications/LibreOffice.app/Contents/MacOS/soffice"
_LO_BIN_LINUX = "soffice"

_HELPER_SRC = Path(__file__).parent / "helper_macro.py"

# registrymodifications.xcu path — stores LO user config including event bindings
def _registry_xcu_path() -> Path:
    if platform.system() == "Darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    return base / "LibreOffice" / "4" / "user" / "registrymodifications.xcu"

# XML snippet that binds our Python macro to the "Application Start" event.
# LibreOffice merges this into its config on startup.
_AUTO_START_ITEM = '''<item oor:path="/org.openoffice.Office.Events/ApplicationEvents/onStartApp">
    <prop oor:name="EventType" oor:op="fuse"><value>Script</value></prop>
    <prop oor:name="Script" oor:op="fuse"><value>vnd.sun.star.script:state_hook_helper.py$start_server?language=Python&amp;location=user</value></prop>
  </item>'''


class LibreOfficeAdapter(Adapter):
    software: ClassVar[str] = "libreoffice"

    def __init__(self, port: int = _HELPER_PORT) -> None:
        self._port = port
        self._base_url = f"http://127.0.0.1:{port}"
        self._connected = False

    # ── connect ───────────────────────────────────────────────────────────────

    def connect(self) -> None:
        self._install_helper()       # copies file and reloads server if already running
        self._register_autostart()   # one-time: write event binding to registry
        self._trigger_macro()        # immediate: trigger via soffice URL
        self._wait_for_server()
        self._warmup_uno()           # always verify UNO is responsive, not just HTTP ping
        self._connected = True

    def _install_helper(self) -> None:
        dest_dir = _user_scripts_dir()
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest = dest_dir / _HELPER_SCRIPT_NAME
        was_updated = not dest.exists() or dest.stat().st_mtime < _HELPER_SRC.stat().st_mtime
        if was_updated:
            shutil.copy2(_HELPER_SRC, dest)
            # Reload the running server so it picks up the new code (e.g. ThreadingHTTPServer).
            # The /reload endpoint shuts down the old server and restarts it in a background
            # thread, so the HTTP response is returned before the shutdown begins.
            if self._ping():
                self._reload_server()

    def _reload_server(self) -> None:
        try:
            req = urllib.request.Request(self._base_url + "/reload")
            with urllib.request.urlopen(req, timeout=5) as resp:
                resp.read()
            time.sleep(2)   # wait for shutdown + module reload + restart
        except Exception:
            pass

    def _register_autostart(self) -> None:
        """Write the onStartApp event binding into registrymodifications.xcu.

        LibreOffice reads this file on startup and binds our macro to the
        'Application Start' event, so the helper server launches automatically
        whenever LibreOffice opens — no manual macro execution ever needed.

        Safe to call while LO is running; takes effect on next LO restart.
        """
        xcu = _registry_xcu_path()
        marker = "state_hook_helper.py$start_server"
        try:
            text = xcu.read_text(encoding="utf-8") if xcu.exists() else ""
        except OSError:
            return  # can't read — skip silently

        # Items to inject (autostart macro + disable Java to suppress JDK dialog)
        _JAVA_ITEM = (
            '<item oor:path="/org.openoffice.Office.Java">'
            '<prop oor:name="Enable" oor:op="fuse"><value>false</value></prop>'
            '</item>'
        )
        items_to_add = []
        if marker not in text:
            items_to_add.append(_AUTO_START_ITEM)
        if "org.openoffice.Office.Java" not in text:
            items_to_add.append(_JAVA_ITEM)

        if not items_to_add:
            return  # nothing to do

        if not text.strip():
            new_text = (
                '<?xml version="1.0" encoding="UTF-8"?>\n'
                '<oor:items xmlns:oor="http://openoffice.org/2001/registry" '
                'xmlns:xs="http://www.w3.org/2001/XMLSchema" '
                'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">\n'
                + "".join(f"  {item}\n" for item in items_to_add)
                + '</oor:items>\n'
            )
        else:
            insert = "".join(f"  {item}\n" for item in items_to_add)
            new_text = text.replace("</oor:items>", f"{insert}</oor:items>")
        try:
            xcu.write_text(new_text, encoding="utf-8")
        except OSError:
            pass  # best-effort; user can still trigger manually

    def _lo_bin(self) -> str:
        if platform.system() == "Darwin":
            return _LO_BIN_MACOS
        return shutil.which("soffice") or _LO_BIN_LINUX

    # Flags passed to every soffice invocation to suppress startup dialogs.
    # Note: --nojava was removed in LO 7.x+ and causes an immediate exit if passed.
    _SOFFICE_FLAGS = [
        "--norestore",          # skip crash-recovery dialog
        "--nofirststartwizard", # skip first-run setup (accepted as no-op in newer LO)
        "--nologo",             # skip splash screen
    ]

    def _is_lo_running(self) -> bool:
        """Return True if a soffice process is currently running."""
        try:
            r = subprocess.run(["pgrep", "-f", "soffice"], capture_output=True, timeout=3)
            return r.returncode == 0
        except Exception:
            return False

    def _start_lo(self) -> None:
        """Launch LibreOffice with a blank Writer document."""
        try:
            subprocess.Popen(
                [self._lo_bin()] + self._SOFFICE_FLAGS + ["--writer"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except FileNotFoundError as e:
            raise AdapterError(f"soffice binary not found: {e}") from e

    def _trigger_macro(self) -> None:
        """Ensure LibreOffice is running and the helper server is started.

        Strategy:
          1. If no soffice process exists, launch one and wait for the process
             to appear (typically <1s on modern hardware).
          2. Relay the macro URL to the running instance with backoff retries.
             LO needs ~5-12s from launch before it can process the relay —
             onStartApp is unreliable on newer LO builds, so we rely on relay.
          3. _wait_for_server() called by connect() polls for up to 45s as a
             final safety net.
        """
        if self._ping():
            return

        # ── step 1: ensure LO process is running ──────────────────────────
        if not self._is_lo_running():
            self._start_lo()
            for _ in range(10):   # wait up to 5s for process to appear
                time.sleep(0.5)
                if self._is_lo_running():
                    break

        # ── step 2: relay macro URL with backoff ──────────────────────────
        # Each iteration: send relay → wait 1s → ping.  If no ping, wait
        # longer before next relay (LO initialises progressively).
        for wait_before in [0, 4, 4, 5]:
            if wait_before:
                time.sleep(wait_before)
            if self._ping():
                return
            try:
                subprocess.Popen(
                    [self._lo_bin()] + self._SOFFICE_FLAGS + [_MACRO_ENTRY],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
            except FileNotFoundError as e:
                raise AdapterError(f"soffice binary not found: {e}") from e
            time.sleep(1)
            if self._ping():
                return

    def _warmup_uno(self, timeout: int = 40) -> None:
        """Poll /execute until UNO is actually responsive (not just HTTP ping)."""
        payload = json.dumps({"code": "True"}).encode()
        for _ in range(timeout):
            try:
                req = urllib.request.Request(
                    self._base_url + "/execute",
                    data=payload,
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(req, timeout=3) as resp:
                    json.loads(resp.read())
                    return
            except Exception:
                pass
            time.sleep(1)

    def _wait_for_server(self, timeout: int = 90) -> None:
        for i in range(timeout):
            if self._ping():
                return
            time.sleep(1)
        raise AdapterError(
            f"LibreOffice helper server didn't start on port {self._port} after {timeout}s.\n"
            "Make sure LibreOffice is running with a document open."
        )

    def _ping(self) -> bool:
        try:
            req = urllib.request.Request(self._base_url + "/ping")
            with urllib.request.urlopen(req, timeout=2):
                return True
        except Exception:
            return False

    # ── lifecycle ─────────────────────────────────────────────────────────────

    def is_alive(self) -> bool:
        return self._connected and self._ping()

    def close(self) -> None:
        self._connected = False

    # ── open file ─────────────────────────────────────────────────────────────

    def open_file(self, file_path: str) -> dict:
        """Open a local file in LibreOffice. Returns {"ok": bool, ...}."""
        if not self._connected:
            raise AdapterError("not connected — call connect() first")
        p = Path(file_path).resolve()
        if not p.exists():
            raise AdapterError(f"source file not found: {p}")
        file_url = p.as_uri()          # file:///absolute/path/to/file.docx
        encoded  = urllib.parse.quote(file_url, safe=":/?=")
        req = urllib.request.Request(
            f"{self._base_url}/open?url={encoded}", method="GET")
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:   # file open can be slow
                return json.loads(resp.read().decode())
        except (urllib.error.URLError, OSError) as e:
            raise AdapterError(f"LibreOffice open_file failed: {e}") from e

    # ── execute ───────────────────────────────────────────────────────────────

    def execute(self, code: str) -> dict:
        """Execute Python/UNO code inside LibreOffice. Returns {"ok": bool, ...}."""
        if not self._connected:
            raise AdapterError("not connected — call connect() first")
        payload = json.dumps({"code": code}).encode("utf-8")
        req = urllib.request.Request(
            self._base_url + "/execute",
            data=payload,
            headers={"Content-Type": "application/json; charset=utf-8"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=_TIMEOUT) as resp:
                return json.loads(resp.read().decode())
        except (urllib.error.URLError, OSError) as e:
            raise AdapterError(f"LibreOffice execute failed: {e}") from e

    # ── snapshot ──────────────────────────────────────────────────────────────

    def snapshot(self) -> CanonicalState:
        if not self._connected:
            raise AdapterError("not connected — call connect() first")
        try:
            req = urllib.request.Request(self._base_url + "/state")
            with urllib.request.urlopen(req, timeout=_TIMEOUT) as resp:
                raw = json.loads(resp.read().decode())
        except (urllib.error.URLError, OSError) as e:
            self._connected = False
            raise AdapterError(f"LibreOffice helper HTTP request failed: {e}") from e

        probe_errors: list[str] = []
        if "error" in raw:
            probe_errors.append(raw["error"])

        docs = raw.get("documents", [])
        active_url = raw.get("active_url")

        # ── per-document state ────────────────────────────────────────────────
        documents_state: list[dict] = []
        for doc in docs:
            d: dict[str, Any] = {
                "url":      doc.get("url"),
                "title":    doc.get("title"),
                "modified": doc.get("modified"),
                "is_active": doc.get("is_active", False),
                "type":     doc.get("type"),
                "doc_props": doc.get("doc_props", {}),
            }
            if doc.get("type") == "writer":
                w = doc.get("writer", {})
                d["writer"] = {
                    "text":               w.get("text", ""),
                    "text_length":        len(w.get("text", "")),
                    "paragraph_count":    w.get("paragraph_count", 0),
                    "paragraphs":         w.get("paragraphs", []),
                    "styles_used":        w.get("styles_used", []),
                    "outline":            w.get("outline", []),
                    "page_style":         w.get("page_style", {}),
                    "doc_stats":          w.get("doc_stats", {}),
                    "footnotes":          w.get("footnotes", []),
                    "footnote_count":     w.get("footnote_count", 0),
                    "table_count":        w.get("table_count", 0),
                    "tables":             w.get("tables", []),
                    "comment_count":      w.get("comment_count", 0),
                    "comments":           w.get("comments", []),
                    "tracked_change_count": w.get("tracked_change_count", 0),
                    "tracked_changes":    w.get("tracked_changes", []),
                    "bookmark_count":     w.get("bookmark_count", 0),
                    "bookmarks":          w.get("bookmarks", []),
                    "image_count":        w.get("image_count", 0),
                    "images":             w.get("images", []),
                    "selected_text":      w.get("selected_text", ""),
                    "cursor_page":        w.get("cursor_page"),
                    "zoom_level":         w.get("zoom_level"),
                }
            elif doc.get("type") == "calc":
                c = doc.get("calc", {})
                d["calc"] = {
                    "sheet_count":   c.get("sheet_count", 0),
                    "sheet_names":   c.get("sheet_names", []),
                    "sheets":        c.get("sheets", []),
                    "active_sheet":  c.get("active_sheet"),
                    "named_ranges":  c.get("named_ranges", []),
                    "cursor_cell":   c.get("cursor_cell"),
                    "zoom_level":    c.get("zoom_level"),
                }
            elif doc.get("type") == "impress":
                i = doc.get("impress", {})
                d["impress"] = {
                    "slide_count":        i.get("slide_count", 0),
                    "page_width":         i.get("page_width"),
                    "page_height":        i.get("page_height"),
                    "page_orientation":   i.get("page_orientation"),
                    "slides":             i.get("slides", []),
                    "master_slide_count": i.get("master_slide_count", 0),
                    "master_slides":      i.get("master_slides", []),
                    "active_slide_index": i.get("active_slide_index"),
                    "zoom_level":         i.get("zoom_level"),
                    "view_mode":          i.get("view_mode"),
                    "presentation":       i.get("presentation", {}),
                    "custom_presentations": i.get("custom_presentations", []),
                }
            documents_state.append(d)

        # ── active document shortcut ──────────────────────────────────────────
        active_docs = [d for d in documents_state if d.get("is_active")]
        active = active_docs[0] if active_docs else (documents_state[0] if documents_state else {})

        # ── app-level state ───────────────────────────────────────────────────
        app: dict[str, Any] = {
            "doc_count": raw.get("doc_count", 0),
            "active_url": active_url,
        }

        # meta fields from active document
        active_title = active.get("title") or active.get("doc_props", {}).get("title")
        active_url_str = active.get("url")
        active_filename = Path(active_url_str).name if active_url_str else None

        return CanonicalState.new(
            self.software,
            meta=Meta(
                software=self.software,
                filename=active_filename,
                window_title=active_title,
                modified=active.get("modified"),
            ),
            state={
                "documents": documents_state,
                "active":    active,
                "app":       app,
            },
            extra={"probe_errors": probe_errors},
        )
