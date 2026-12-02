"""JupyterLab synthesis pipeline — Jupyter Server REST API pass code execution.

State reading: JupyterLabAdapter (REST API for notebooks, sessions, kernels).
State writing: Python pass code that calls the Jupyter REST API and kernel
WebSocket protocol to open notebooks, execute cells, insert cells, etc.

Requires a running jupyter-lab or jupyter-server instance.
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

from .registry import register
from ._generic_live import GenericLivePipeline, _remap_pass_code


def _discover_server() -> tuple[str, str]:
    """Discover a running Jupyter server's URL and token."""
    try:
        out = subprocess.check_output(
            ["jupyter", "server", "list", "--json"],
            stderr=subprocess.DEVNULL, text=True, timeout=10,
        )
        for line in out.strip().splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                info = json.loads(line)
                url = (info.get("url") or "").rstrip("/")
                token = info.get("token") or ""
                if url:
                    return url, token
            except json.JSONDecodeError:
                continue
    except Exception:
        pass
    return "", ""


@register("jupyterlab")
class JupyterLabSynthPipeline(GenericLivePipeline):
    SOFTWARE = "jupyterlab"
    DEFAULT_PORT = 8888

    def __init__(self, *args, jupyter_token: str = "", **kwargs):
        kwargs.setdefault("pass_code_lang", "python")
        super().__init__(*args, **kwargs)
        self.jupyter_token = jupyter_token
        self._base_url = f"http://127.0.0.1:{self.app_port}"

    # ── helpers ──────────────────────────────────────────────────────────────

    def _auth_headers(self) -> dict[str, str]:
        h: dict[str, str] = {"Accept": "application/json"}
        if self.jupyter_token:
            h["Authorization"] = f"token {self.jupyter_token}"
        return h

    def _api_request(self, method: str, path: str,
                     body: dict | None = None,
                     params: dict | None = None,
                     timeout: float = 15.0):
        url = f"{self._base_url}{path}"
        if params:
            url += "?" + urllib.parse.urlencode(params)
        data = json.dumps(body).encode() if body is not None else None
        headers = {**self._auth_headers()}
        if data is not None:
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(url, data=data, method=method, headers=headers)
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read()
            if not raw:
                return {}
            return json.loads(raw)

    def _api_get(self, path: str, **params):
        return self._api_request("GET", path, params=params)

    def _api_post(self, path: str, body: dict | None = None):
        return self._api_request("POST", path, body=body)

    def _api_put(self, path: str, body: dict):
        return self._api_request("PUT", path, body=body)

    def _api_patch(self, path: str, body: dict):
        return self._api_request("PATCH", path, body=body)

    def _api_delete(self, path: str) -> None:
        url = f"{self._base_url}{path}"
        req = urllib.request.Request(url, method="DELETE", headers=self._auth_headers())
        try:
            with urllib.request.urlopen(req, timeout=10):
                pass
        except urllib.error.HTTPError as e:
            if e.code not in (204, 404):
                raise

    # ── kernel execution via WebSocket ───────────────────────────────────────

    def _kernel_execute(self, kernel_id: str, code: str,
                        timeout: float = 120.0) -> dict:
        """Execute code in a kernel via the WebSocket protocol.

        Returns {"status": "ok"|"error", "outputs": [...], "error": ...}.
        """
        import uuid
        import websocket

        ws_url = self._base_url.replace("http://", "ws://").replace(
            "https://", "wss://")
        ws_url = f"{ws_url}/api/kernels/{kernel_id}/channels"
        if self.jupyter_token:
            ws_url += f"?token={urllib.parse.quote(self.jupyter_token)}"

        msg_id = str(uuid.uuid4())
        session_id = str(uuid.uuid4())
        msg = {
            "header": {
                "msg_id": msg_id,
                "msg_type": "execute_request",
                "username": "synth",
                "session": session_id,
                "date": "",
                "version": "5.3",
            },
            "parent_header": {},
            "metadata": {},
            "content": {
                "code": code,
                "silent": False,
                "store_history": True,
                "user_expressions": {},
                "allow_stdin": False,
                "stop_on_error": True,
            },
            "buffers": [],
            "channel": "shell",
        }

        ws = websocket.create_connection(ws_url, timeout=timeout)
        try:
            ws.send(json.dumps(msg))

            result: dict = {"status": "unknown", "outputs": []}
            deadline = time.time() + timeout
            while time.time() < deadline:
                ws.settimeout(max(1.0, deadline - time.time()))
                try:
                    raw = ws.recv()
                except websocket.WebSocketTimeoutException:
                    break
                reply = json.loads(raw)
                parent_id = reply.get("parent_header", {}).get("msg_id", "")
                if parent_id != msg_id:
                    continue
                msg_type = (reply.get("msg_type")
                            or reply.get("header", {}).get("msg_type", ""))
                if msg_type == "execute_reply":
                    content = reply.get("content", {})
                    result["status"] = content.get("status", "unknown")
                    if content.get("status") == "error":
                        result["error"] = {
                            "ename": content.get("ename"),
                            "evalue": content.get("evalue"),
                        }
                    return result
                if msg_type in ("stream", "execute_result",
                                "display_data", "error"):
                    result["outputs"].append(reply.get("content", {}))

            return result
        finally:
            ws.close()

    def _kernel_execute_all_cells(self, kernel_id: str, nb_path: str,
                                  timeout_per_cell: float = 60.0) -> dict:
        """Read notebook cells and execute each code cell sequentially."""
        nb = self._api_get(f"/api/contents/{urllib.parse.quote(nb_path, safe='/')}",
                           content="1")
        cells = (nb.get("content") or {}).get("cells") or []
        executed = 0
        errors = []
        for i, cell in enumerate(cells):
            if cell.get("cell_type") != "code":
                continue
            src = cell.get("source", "")
            if isinstance(src, list):
                src = "".join(src)
            if not src.strip():
                continue
            r = self._kernel_execute(kernel_id, src, timeout=timeout_per_cell)
            executed += 1
            if r.get("status") == "error":
                errors.append({"cell": i, "error": r.get("error")})
        return {"executed": executed, "errors": errors}

    def _warm_kernel(self, kernel_id: str, timeout: float = 30.0) -> None:
        """Send a no-op execute via WebSocket to transition kernel to idle.

        jupyter_server 2.x + ipykernel 7.x sometimes keeps a kernel in
        "starting" state until a WebSocket client actually connects and
        triggers the first execute.
        """
        import uuid
        try:
            import websocket
        except ImportError:
            time.sleep(2)
            return

        ws_url = self._base_url.replace("http://", "ws://").replace(
            "https://", "wss://")
        ws_url = f"{ws_url}/api/kernels/{kernel_id}/channels"
        if self.jupyter_token:
            ws_url += f"?token={urllib.parse.quote(self.jupyter_token)}"

        msg_id = str(uuid.uuid4())
        msg = {
            "header": {
                "msg_id": msg_id, "msg_type": "execute_request",
                "username": "synth", "session": str(uuid.uuid4()),
                "date": "", "version": "5.3",
            },
            "parent_header": {}, "metadata": {},
            "content": {
                "code": "pass", "silent": True, "store_history": False,
                "user_expressions": {}, "allow_stdin": False,
                "stop_on_error": True,
            },
            "buffers": [], "channel": "shell",
        }

        try:
            ws = websocket.create_connection(ws_url, timeout=timeout)
            ws.send(json.dumps(msg))
            deadline = time.time() + timeout
            while time.time() < deadline:
                ws.settimeout(max(1.0, deadline - time.time()))
                try:
                    raw = ws.recv()
                    reply = json.loads(raw)
                    mt = reply.get("msg_type") or reply.get(
                        "header", {}).get("msg_type", "")
                    pid = reply.get("parent_header", {}).get("msg_id", "")
                    if mt == "execute_reply" and pid == msg_id:
                        break
                except Exception:
                    break
            ws.close()
        except Exception:
            time.sleep(2)

    # ── pipeline overrides ───────────────────────────────────────────────────

    def _launch_app(self) -> None:
        # Check if server is already reachable
        try:
            req = urllib.request.Request(
                f"{self._base_url}/api/status",
                headers=self._auth_headers(),
            )
            with urllib.request.urlopen(req, timeout=5) as r:
                data = json.loads(r.read())
            if data.get("version"):
                return
        except Exception:
            pass

        # Try to discover a running server on another port
        url, token = _discover_server()
        if url:
            self._base_url = url
            self.jupyter_token = token
            return

        # Launch jupyter-lab
        cmd = [
            "jupyter", "lab",
            f"--port={self.app_port}",
            "--no-browser",
            "--ServerApp.token=",
            "--ServerApp.disable_check_xsrf=True",
            "--ServerApp.allow_origin=*",
        ]
        subprocess.Popen(
            cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        deadline = time.time() + 30
        while time.time() < deadline:
            try:
                req = urllib.request.Request(f"{self._base_url}/api/status")
                with urllib.request.urlopen(req, timeout=3) as r:
                    json.loads(r.read())
                return
            except Exception:
                time.sleep(1)
        raise RuntimeError(
            f"JupyterLab did not start on port {self.app_port} within 30s")

    def _make_adapter(self):
        from ...adapter.jupyterlab.adapter import JupyterLabAdapter
        a = JupyterLabAdapter(
            base_url=self._base_url,
            token=self.jupyter_token or None,
        )
        a.connect()
        return a

    def _reset_state(self, adapter) -> dict:
        """Shut down all sessions/kernels and remove leftover notebooks."""
        try:
            sessions = self._api_get("/api/sessions")
            for s in (sessions if isinstance(sessions, list) else []):
                try:
                    self._api_delete(f"/api/sessions/{s['id']}")
                except Exception:
                    pass
            kernels = self._api_get("/api/kernels")
            for k in (kernels if isinstance(kernels, list) else []):
                try:
                    self._api_delete(f"/api/kernels/{k['id']}")
                except Exception:
                    pass
            time.sleep(0.5)
        except Exception:
            pass
        return {"ok": True}

    def _load_source(self, adapter) -> dict:
        """Upload source notebook to server root and create a session for it."""
        if not self.source_file_path:
            return {"ok": True}

        src = Path(self.source_file_path)
        if not src.exists():
            return {"ok": False, "error": f"source file not found: {src}"}

        name = src.name

        # Upload via contents API
        try:
            content = json.loads(src.read_text(encoding="utf-8"))
            self._api_put(f"/api/contents/{urllib.parse.quote(name, safe='')}", {
                "type": "notebook",
                "format": "json",
                "content": content,
            })
        except Exception as e:
            return {"ok": False, "error": f"upload failed: {e}"}

        # Create session (opens notebook with a kernel)
        try:
            session = self._api_post("/api/sessions", {
                "path": name,
                "name": name,
                "type": "notebook",
                "kernel": {"name": "python3"},
            })
        except Exception as e:
            return {"ok": False, "error": f"session create failed: {e}"}

        # Warm up the kernel: jupyter_server 2.x may keep it in "starting"
        # until a WebSocket client connects and executes code.
        kernel_id = (session.get("kernel") or {}).get("id")
        if kernel_id:
            self._warm_kernel(kernel_id)

        return {"ok": True}

    def _execute_pass(self, adapter, pass_code: str) -> dict:
        """Execute Python pass code with Jupyter API helpers in scope.

        Available in pass code context:
          base_url, token, api_get, api_post, api_put, api_patch, api_delete,
          kernel_execute, kernel_execute_all_cells, time, json, Path, urllib
        """
        if "__LOAD_SOURCE__" in pass_code:
            self._load_source(adapter)

        ctx = {
            "base_url": self._base_url,
            "token": self.jupyter_token,
            "api_get": self._api_get,
            "api_post": self._api_post,
            "api_put": self._api_put,
            "api_patch": self._api_patch,
            "api_delete": self._api_delete,
            "kernel_execute": self._kernel_execute,
            "kernel_execute_all_cells": self._kernel_execute_all_cells,
            "time": time,
            "json": json,
            "Path": Path,
            "urllib": urllib,
            "os": os,
        }

        try:
            exec(pass_code, ctx)
            return {"ok": True}
        except Exception as e:
            return {"ok": False, "error": str(e)}
