"""Chrome synthesis pipeline — CDP JavaScript pass code execution.

State reading: CDP (via ChromeAdapter).
State writing: JavaScript via CDP Runtime.evaluate — navigate, open tabs,
scroll, interact with page APIs, etc.

Chrome must be launched with --remote-debugging-port=9223 before synthesis.
On macOS, kill existing Chrome first or use --user-data-dir to avoid single-
instance conflicts (see state_hooks/notes/chrome.md).
"""
from __future__ import annotations

import json
import os
import platform
import shutil
import subprocess
import time
from pathlib import Path

from .registry import register
from ._generic_live import GenericLivePipeline


def _chrome_bin() -> str:
    if platform.system() == "Darwin":
        app = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
        if os.path.exists(app):
            return app
    return shutil.which("google-chrome") or shutil.which("chromium") or "google-chrome"


@register("chrome")
class ChromeSynthPipeline(GenericLivePipeline):
    SOFTWARE     = "chrome"
    DEFAULT_PORT = 9223

    def __init__(self, *args, **kwargs):
        kwargs.setdefault("pass_code_lang", "javascript")
        super().__init__(*args, **kwargs)

    def _launch_app(self) -> None:
        import urllib.request
        try:
            with urllib.request.urlopen(
                f"http://127.0.0.1:{self.app_port}/json/version", timeout=3
            ) as r:
                data = json.loads(r.read())
            if data.get("Browser"):
                return
        except Exception:
            pass

        user_data = os.environ.get(
            "CHROME_SYNTH_USER_DATA",
            "/tmp/chrome-synth-profile",
        )
        cmd = [
            _chrome_bin(),
            f"--remote-debugging-port={self.app_port}",
            "--remote-allow-origins=*",
            "--no-first-run",
            "--no-default-browser-check",
            f"--user-data-dir={user_data}",
        ]
        subprocess.Popen(
            cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        deadline = time.time() + 15
        while time.time() < deadline:
            try:
                with urllib.request.urlopen(
                    f"http://127.0.0.1:{self.app_port}/json/version", timeout=2
                ):
                    return
            except Exception:
                time.sleep(1)
        raise RuntimeError(
            f"Chrome did not start with CDP on port {self.app_port} within 15s"
        )

    def _make_adapter(self):
        from ...adapter.chrome.adapter import ChromeAdapter
        a = ChromeAdapter(port=self.app_port)
        a.connect()
        return a

    def _reset_state(self, adapter) -> dict:
        """Reset browser state: close extra tabs, navigate to blank page."""
        try:
            tabs = self._list_tabs()
            if len(tabs) > 1:
                for t in tabs[1:]:
                    self._close_target(t["id"])
                time.sleep(0.5)

            try:
                adapter._cdp.send_command(
                    "Page.navigate", {"url": "about:blank"}, timeout=5.0,
                )
            except Exception:
                pass
            time.sleep(0.5)
            self._reconnect_cdp(adapter)
        except Exception:
            pass
        return {"ok": True}

    def _load_source(self, adapter) -> dict:
        """Navigate to the source file (file:// or http(s):// URL)."""
        if not self.source_file_path:
            return {"ok": True}
        src = self.source_file_path
        if src.startswith(("http://", "https://")):
            try:
                self._navigate_new_tab(adapter, src, wait_secs=3.0)
                return {"ok": True}
            except Exception as e:
                return {"ok": False, "error": str(e)}
        p = Path(src)
        if p.exists():
            url = f"file://{p.resolve()}"
            try:
                self._navigate_new_tab(adapter, url, wait_secs=2.0)
                return {"ok": True}
            except Exception as e:
                return {"ok": False, "error": str(e)}
        return {"ok": False, "error": f"source file not found: {p}"}

    # -- pass-code directives ---------------------------------------------------
    # Pass code may contain header directives parsed before evaluation:
    #   // __CDP_NAVIGATE__: <url>    — navigate the active tab to <url> first
    #   // __CDP_WAIT__: <ms>         — wait <ms> milliseconds after navigation
    #                                   (default 2000 if omitted)
    # After navigation + wait, the remaining JS is evaluated in the NEW page
    # context.  This is required for chrome:// pages where privileged APIs
    # (chrome.settingsPrivate, chrome.bookmarks, etc.) are only available
    # after the WebUI page has fully loaded.

    _NAVIGATE_PREFIX  = "// __CDP_NAVIGATE__:"
    _WAIT_PREFIX      = "// __CDP_WAIT__:"
    _PREFS_PREFIX     = "// __PREFS_MODIFY__:"
    _OPEN_TAB_PREFIX  = "// __OPEN_TAB__:"
    _CDP_CMD_PREFIX   = "// __CDP_COMMAND__:"
    _RESIZE_WIN_PREFIX = "// __RESIZE_CURRENT_WINDOW__:"

    def _parse_navigate_directives(self, pass_code: str):
        """Extract optional directives from header lines.

        Returns (navigate_url | None, wait_secs, prefs_patch | None,
                 open_tabs: list[str], cdp_commands: list[tuple[str,dict]],
                 resize_window: str | None, remaining_js).
        """
        lines = pass_code.split("\n")
        navigate_url = None
        wait_secs = 2.0
        prefs_patch = None
        open_tabs: list[str] = []
        cdp_commands: list[tuple[str, dict]] = []
        resize_window: str | None = None
        code_start = 0

        for i, line in enumerate(lines):
            s = line.strip()
            if s.startswith(self._NAVIGATE_PREFIX):
                navigate_url = s[len(self._NAVIGATE_PREFIX):].strip()
                code_start = i + 1
            elif s.startswith(self._WAIT_PREFIX):
                try:
                    wait_secs = int(s[len(self._WAIT_PREFIX):].strip()) / 1000.0
                except ValueError:
                    pass
                code_start = i + 1
            elif s.startswith(self._PREFS_PREFIX):
                try:
                    prefs_patch = json.loads(s[len(self._PREFS_PREFIX):].strip())
                except json.JSONDecodeError:
                    pass
                code_start = i + 1
            elif s.startswith(self._OPEN_TAB_PREFIX):
                url = s[len(self._OPEN_TAB_PREFIX):].strip()
                if url:
                    open_tabs.append(url)
                code_start = i + 1
            elif s.startswith(self._CDP_CMD_PREFIX):
                raw = s[len(self._CDP_CMD_PREFIX):].strip()
                try:
                    cmd = json.loads(raw)
                    method = cmd.pop("method", None)
                    if method:
                        cdp_commands.append((method, cmd.get("params", {})))
                except json.JSONDecodeError:
                    pass
                code_start = i + 1
            elif s.startswith(self._RESIZE_WIN_PREFIX):
                resize_window = s[len(self._RESIZE_WIN_PREFIX):].strip()
                code_start = i + 1
            elif s == "" or s.startswith("//"):
                code_start = i + 1
            else:
                break

        remaining = "\n".join(lines[code_start:]).strip()
        return navigate_url, wait_secs, prefs_patch, open_tabs, cdp_commands, resize_window, remaining

    def _kill_chrome(self) -> None:
        """Kill all Chrome processes and wait for them to exit."""
        for proc in subprocess.run(
            ["pgrep", "-f", "Google Chrome"], capture_output=True, text=True,
        ).stdout.strip().split("\n"):
            if proc.strip():
                try:
                    subprocess.run(["kill", proc.strip()], capture_output=True)
                except Exception:
                    pass
        time.sleep(2)

    def _apply_prefs_patch(self, patch: dict) -> dict:
        """Stop Chrome, patch Preferences file (and optionally Web Data / History
        SQLite), then restart Chrome.

        Special keys in the patch dict:
          __webdata_sql__: list[str]  — SQL statements to run on Web Data SQLite
                                        (executed while Chrome is stopped)
          __history_sql__: list[str]  — SQL statements to run on History SQLite
                                        (executed while Chrome is stopped)

        Returns {"ok": bool, "error": str | None}.
        """
        user_data = os.environ.get(
            "CHROME_SYNTH_USER_DATA", "/tmp/chrome-synth-profile",
        )
        prefs_path = Path(user_data) / "Default" / "Preferences"
        webdata_path = Path(user_data) / "Default" / "Web Data"

        self._kill_chrome()

        # Extract special keys before merging
        webdata_sql = patch.pop("__webdata_sql__", None)
        history_sql = patch.pop("__history_sql__", None)
        remove_macs = patch.pop("__secure_prefs_remove_macs__", None)
        local_state_patch = patch.pop("__local_state_patch__", None)

        # Patch Preferences JSON (if there's anything left after popping specials)
        if patch:
            try:
                prefs = json.loads(prefs_path.read_text(encoding="utf-8"))
            except Exception as e:
                return {"ok": False, "error": f"read prefs: {e}"}

            def _deep_merge(base: dict, overlay: dict) -> dict:
                for k, v in overlay.items():
                    if isinstance(v, dict) and isinstance(base.get(k), dict):
                        _deep_merge(base[k], v)
                    else:
                        base[k] = v
                return base

            _deep_merge(prefs, patch)
            prefs_path.write_text(
                json.dumps(prefs, ensure_ascii=False, indent=2), encoding="utf-8",
            )

        # Remove MAC entries from Secure Preferences to bypass integrity check
        if remove_macs:
            secure_prefs_path = Path(user_data) / "Default" / "Secure Preferences"
            if secure_prefs_path.exists():
                try:
                    sp = json.loads(secure_prefs_path.read_text(encoding="utf-8"))
                    macs = sp.get("protection", {}).get("macs", {})
                    for key in remove_macs:
                        macs.pop(key, None)
                    # Also remove super_mac to prevent full-reset detection
                    sp.get("protection", {}).pop("super_mac", None)
                    secure_prefs_path.write_text(
                        json.dumps(sp, ensure_ascii=False, indent=2),
                        encoding="utf-8",
                    )
                except Exception:
                    pass

        # Patch Local State JSON (browser-level, not profile-level)
        if local_state_patch:
            ls_path = Path(user_data) / "Local State"
            if ls_path.exists():
                try:
                    ls = json.loads(ls_path.read_text(encoding="utf-8"))

                    def _deep_merge_ls(base: dict, overlay: dict) -> dict:
                        for k, v in overlay.items():
                            if isinstance(v, dict) and isinstance(base.get(k), dict):
                                _deep_merge_ls(base[k], v)
                            else:
                                base[k] = v
                        return base

                    _deep_merge_ls(ls, local_state_patch)
                    ls_path.write_text(
                        json.dumps(ls, ensure_ascii=False, indent=2),
                        encoding="utf-8",
                    )
                except Exception as e:
                    return {"ok": False, "error": f"local state patch: {e}"}

        # Execute SQL on Web Data SQLite (search engines, autofill, etc.)
        if webdata_sql and webdata_path.exists():
            import sqlite3
            try:
                conn = sqlite3.connect(str(webdata_path))
                for sql in webdata_sql:
                    conn.execute(sql)
                conn.commit()
                conn.close()
            except Exception as e:
                return {"ok": False, "error": f"webdata sql: {e}"}

        # Execute SQL on History SQLite (browsing history, visits, etc.)
        if history_sql:
            history_path = Path(user_data) / "Default" / "History"
            if history_path.exists():
                import sqlite3
                try:
                    conn = sqlite3.connect(str(history_path))
                    for sql in history_sql:
                        conn.execute(sql)
                    conn.commit()
                    conn.close()
                except Exception as e:
                    return {"ok": False, "error": f"history sql: {e}"}

        self._launch_app()
        return {"ok": True}

    def _navigate_new_tab(self, adapter, url: str, wait_secs: float = 2.0) -> None:
        """Navigate by opening a new tab and closing the old one.

        Chrome's cross-process navigation (about:blank → chrome://) kills
        the CDP WebSocket. Opening a new tab via the HTTP debug API avoids
        this: the new tab gets its own WebSocket from the start.
        """
        import urllib.parse
        import urllib.request
        from ...adapter.core.transports.cdp import CDPClient

        old_tabs = self._list_tabs()

        # URL-encode the target so & and ? in it aren't parsed as HTTP
        # query-param separators by the /json/new endpoint.
        encoded_url = urllib.parse.quote(url, safe='')
        try:
            req = urllib.request.Request(
                f"http://127.0.0.1:{self.app_port}/json/new?{encoded_url}",
                method="PUT",
            )
            with urllib.request.urlopen(req, timeout=5) as r:
                r.read()
        except Exception:
            pass

        time.sleep(wait_secs)

        for t in old_tabs:
            self._close_target(t["id"])

        time.sleep(0.5)

        # Reconnect using hostname + path prefix — sites may rewrite query
        # params on redirect (Google adds sei=, drops tbm= etc.).
        parsed = urllib.parse.urlparse(url)
        host = parsed.hostname or ""
        path = parsed.path or "/"
        adapter.close()
        adapter._cdp = CDPClient(
            port=self.app_port,
            page_filter=lambda p: host in (p.get("url") or "")
                                  and path in (p.get("url") or ""),
        ).connect()

    def _reconnect_cdp(self, adapter, url_substring: str | None = None) -> None:
        """Reconnect the adapter's CDP client to the current page target."""
        from ...adapter.core.transports.cdp import CDPClient
        adapter.close()
        page_filter = None
        if url_substring:
            sub = url_substring
            page_filter = lambda p: sub in (p.get("url") or "")
        adapter._cdp = CDPClient(
            port=self.app_port, page_filter=page_filter
        ).connect()

    def _resize_current_window(self, adapter, position: str) -> None:
        """Resize the current window using CDP Browser domain.

        position: "left_half", "right_half", or a JSON bounds object.
        Uses the adapter's own CDP connection (no CORS restrictions).
        """
        try:
            dims = adapter._cdp.evaluate(
                "({availWidth: screen.availWidth, availHeight: screen.availHeight, "
                "availTop: screen.availTop || 0})",
                return_by_value=True, timeout=5.0,
            )
            if not dims:
                return
            half_w = dims["availWidth"] // 2
            full_h = dims["availHeight"]
            top_off = dims.get("availTop", 0)

            if position == "left_half":
                bounds = {"left": 0, "top": top_off, "width": half_w, "height": full_h}
            elif position == "right_half":
                bounds = {"left": half_w, "top": top_off, "width": half_w, "height": full_h}
            else:
                bounds = json.loads(position)

            r = adapter._cdp.send_command(
                "Browser.getWindowForTarget", {}, timeout=3.0,
            )
            wid = r.get("windowId")
            if wid is None:
                return
            adapter._cdp.send_command("Browser.setWindowBounds", {
                "windowId": wid, "bounds": {"windowState": "normal"},
            }, timeout=3.0)
            time.sleep(0.2)
            adapter._cdp.send_command("Browser.setWindowBounds", {
                "windowId": wid, "bounds": bounds,
            }, timeout=3.0)
        except Exception:
            pass

    def _execute_pass(self, adapter, pass_code: str) -> dict:
        """Execute JS pass code in the active tab via CDP.

        Supports header directives:
          // __LOAD_SOURCE__           — open the task's source file (preload=False)
          // __PREFS_MODIFY__: {json}   — stop Chrome, patch Preferences, restart
          // __CDP_NAVIGATE__: <url>    — open URL in a new tab
          // __CDP_WAIT__: <ms>         — wait after navigation
          // __OPEN_TAB__: <url>        — open URL in a new background tab (repeatable)
        """
        # preload=False tasks: opening the source file is part of the task.
        if "__LOAD_SOURCE__" in pass_code:
            self._load_source(adapter)
        try:
            navigate_url, wait_secs, prefs_patch, open_tabs, cdp_commands, resize_window, js_body = \
                self._parse_navigate_directives(pass_code)

            if prefs_patch:
                r = self._apply_prefs_patch(prefs_patch)
                if not r["ok"]:
                    return r
                self._reconnect_cdp(adapter)

            if resize_window:
                self._resize_current_window(adapter, resize_window)
                time.sleep(0.5)

            for tab_url in open_tabs:
                self._open_background_tab(tab_url)
                time.sleep(1.0)

            if navigate_url:
                self._navigate_new_tab(adapter, navigate_url, wait_secs)

            for method, params in cdp_commands:
                adapter._cdp.send_command(method, params, timeout=10.0)

            if not js_body:
                return {"ok": True}

            is_async = "await " in js_body
            if is_async and not js_body.startswith("(async"):
                js_body = f"(async function() {{\n{js_body}\n}})()"

            result = adapter._cdp.evaluate(
                js_body,
                return_by_value=True,
                await_promise=is_async,
                user_gesture=True,
                timeout=30.0,
            )
            if isinstance(result, dict) and result.get("ok") is False:
                return {"ok": False, "error": str(result.get("error", result))}
            if isinstance(result, str) and result.startswith("ERROR:"):
                return {"ok": False, "error": result}
            return {"ok": True}
        except Exception as e:
            error_str = str(e)
            # chrome.send() for certain operations (setDefaultSearchEngine, etc.)
            # causes the settings page to reload, dropping the CDP WebSocket.
            # The command itself succeeds — reconnect and report success.
            if "Connection to remote host was lost" in error_str or \
               "socket is already closed" in error_str or \
               "Connection reset by peer" in error_str or \
               "Broken pipe" in error_str:
                url_sub = navigate_url or "chrome://"
                for attempt in range(4):
                    time.sleep(2)
                    try:
                        self._reconnect_cdp(adapter, url_substring=url_sub)
                        return {"ok": True}
                    except Exception:
                        continue
            return {"ok": False, "error": error_str}

    # -- helpers --------------------------------------------------------------

    def _open_background_tab(self, url: str) -> None:
        """Open a new tab via CDP HTTP API without closing the current one."""
        import urllib.request
        try:
            req = urllib.request.Request(
                f"http://127.0.0.1:{self.app_port}/json/new?{url}",
                method="PUT",
            )
            with urllib.request.urlopen(req, timeout=5) as r:
                r.read()
        except Exception:
            pass

    def _list_tabs(self) -> list[dict]:
        import urllib.request
        try:
            with urllib.request.urlopen(
                f"http://127.0.0.1:{self.app_port}/json", timeout=3
            ) as r:
                pages = json.loads(r.read())
            return [p for p in pages if p.get("type") == "page"]
        except Exception:
            return []

    def _close_target(self, target_id: str) -> None:
        import urllib.request
        try:
            urllib.request.urlopen(
                f"http://127.0.0.1:{self.app_port}/json/close/{target_id}",
                timeout=3,
            )
        except Exception:
            pass
