"""VSCode synthesis pipeline.

State reading: CDP DOM probe (tabs, terminal, git branch from DOM).
State writing: Python subprocess — modify files directly + 'code' CLI to open them.

Path virtualization (macOS ↔ Ubuntu):
  Task instructions reference Linux paths (/home/user/projects/...).
  On macOS these don't exist, so we mirror them under SYNTH_USER_HOME.
  On Ubuntu the paths are real — no remapping needed.
"""
from __future__ import annotations

import os
import platform
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

import json as _json

from .registry import register
from ._generic_live import GenericLivePipeline
from ...adapter.core.filesystem import _get_fs_root as _generic_fs_root


# ── path virtualization ───────────────────────────────────────────────────────

def _synth_user_home() -> Path:
    """Return the local equivalent of /home/user for synthesis.

    macOS: a writable mirror under /path/to/project
    Linux: /home/user  (task paths are real, no remapping)
    """
    if platform.system() == "Darwin":
        return Path(os.environ.get(
            "VSCODE_SYNTH_HOME",
            "/path/to/project",
        ))
    return Path("/home/user")


def _to_local_path(canonical: str) -> str:
    """Map /home/user/... → writable local equivalent."""
    if canonical.startswith("/home/user/"):
        rel = canonical[len("/home/user/"):]
        return str(_synth_user_home() / rel)
    return canonical


def _needs_remapping() -> bool:
    return platform.system() == "Darwin"


def _get_fs_root() -> str | None:
    """Return the filesystem root where pass code writes task files."""
    return str(_synth_user_home()) if _needs_remapping() else "/home/user"


def _code_bin() -> str:
    """Return the VS Code CLI binary path."""
    if platform.system() == "Darwin":
        macos = "/Applications/Visual Studio Code.app/Contents/Resources/app/bin/code"
        if os.path.exists(macos):
            return macos
    return shutil.which("code") or "code"


# ── pipeline ──────────────────────────────────────────────────────────────────

@register("vscode")
class VSCodeSynthPipeline(GenericLivePipeline):
    SOFTWARE     = "vscode"
    DEFAULT_PORT = 9229   # code --remote-debugging-port=9229

    def __init__(self, *args, **kwargs):
        kwargs.setdefault("pass_code_lang", "python")
        super().__init__(*args, **kwargs)

    # ── app launch ────────────────────────────────────────────────────────────

    def _launch_app(self) -> None:
        from ...adapter.vscode.adapter import VSCodeAdapter, AdapterError
        adapter = VSCodeAdapter(port=self.app_port)
        try:
            adapter.connect()
            adapter.close()
        except (AdapterError, Exception) as e:
            err = str(e)
            if any(k in err for k in ("403", "remote-allow-origins", "timed out",
                                       "Connection timed out", "All", "recv failed")):
                subprocess.run(["pkill", "-9", "-f", "Visual Studio Code"], check=False)
                time.sleep(3)
            adapter.launch_if_needed(workspace=self.source_file_path)

    def _make_adapter(self):
        from ...adapter.vscode.adapter import VSCodeAdapter
        a = VSCodeAdapter(port=self.app_port)
        a.connect()
        return a

    # ── state enrichment ────────────────────────────────────────────────────────

    @staticmethod
    def _settings_json_path() -> str:
        if platform.system() == "Darwin":
            return os.path.expanduser(
                "~/Library/Application Support/Code/User/settings.json")
        return os.path.expanduser("~/.config/Code/User/settings.json")

    @staticmethod
    def _extensions_dir() -> str:
        return os.path.expanduser("~/.vscode/extensions")

    # ── reset (close leftover editors so PRE is clean) ─────────────────────────

    def _reset_state(self, adapter) -> dict:
        """Close all open editors so a previous task's files don't leak into PRE.

        VS Code reads workbench state via DOM (no command-service access from raw
        CDP), so we close editors with the built-in 'Close All Editors' keychord
        (⌘K ⌘W on macOS, Ctrl+K Ctrl+W on Linux) via CDP Input. Best-effort —
        never fails the pipeline. NOTE: validate against a live VS Code; if the
        chord doesn't register, fall back to relaunch.
        """
        mod = 4 if platform.system() == "Darwin" else 2   # CDP: Meta=4, Ctrl=2
        def _key(letter, vk):
            for typ in ("keyDown", "keyUp"):
                try:
                    adapter._cdp.send_command("Input.dispatchKeyEvent", {
                        "type": typ, "modifiers": mod, "key": letter,
                        "code": f"Key{letter.upper()}", "windowsVirtualKeyCode": vk,
                        "nativeVirtualKeyCode": vk,
                    }, timeout=3.0)
                except Exception:
                    pass
        try:
            _key("k", 75); _key("w", 87)   # the close-all-editors chord
            time.sleep(0.5)
        except Exception:
            pass
        return {"ok": True}

    # ── path helpers ──────────────────────────────────────────────────────────

    def _find_canonical_source_path(self) -> str | None:
        """Extract the /home/user/... path matching source_file_path from instruction."""
        if not self.source_file_path or not self.task_instruction:
            return None
        src_name = Path(self.source_file_path).name
        # Find all /home/user/... paths in the instruction
        patterns = re.findall(r'/home/user/[^\s,"\'\)\`]+', self.task_instruction)
        # Prefer the one whose basename matches the source file
        for p in patterns:
            if Path(p).name == src_name:
                return p
        return patterns[0] if patterns else None

    def _get_path_pair(self) -> tuple[str | None, str | None]:
        """Return (local_path, canonical_path) for the source file."""
        canonical = self._find_canonical_source_path()
        if not canonical:
            return self.source_file_path, None
        local = _to_local_path(canonical) if _needs_remapping() else canonical
        return local, canonical

    # ── source file setup ─────────────────────────────────────────────────────

    def _load_source(self, adapter) -> dict:
        """Copy source file to local synthesis path and open in VS Code.

        VS Code tasks have no separate reset step; this is the file-open
        interface. Handles zip archives: extracts to the target directory first,
        then opens the extracted folder/file.
        """
        if not self.source_file_path:
            return {"ok": True}

        src = Path(self.source_file_path)
        local_path, canonical_path = self._get_path_pair()

        if _needs_remapping() and canonical_path:
            dest = Path(local_path)
        else:
            dest = src

        # Zip archives: extract to the target directory
        if src.suffix.lower() == ".zip":
            import zipfile
            extract_dir = dest.parent
            extract_dir.mkdir(parents=True, exist_ok=True)
            with zipfile.ZipFile(str(src), "r") as zf:
                zf.extractall(str(extract_dir))
            # Open the extracted directory (strip .zip from name)
            extracted = extract_dir / src.stem
            open_path = str(extracted) if extracted.is_dir() else str(extract_dir)
        elif _needs_remapping() and canonical_path and str(dest) != self.source_file_path:
            dest.parent.mkdir(parents=True, exist_ok=True)
            if src.is_dir():
                if dest.exists():
                    shutil.rmtree(dest)
                shutil.copytree(str(src), str(dest))
            else:
                shutil.copy2(self.source_file_path, dest)
            open_path = str(dest)
        else:
            open_path = self.source_file_path

        subprocess.run(
            [_code_bin(), "--reuse-window", open_path],
            capture_output=True, timeout=10,
        )
        time.sleep(2)
        return {"ok": True}

    # ── filesystem probe (add VS Code config files) ────────────────────────────

    _VSCODE_CONFIG_FILES = [
        "keybindings.json", "settings.json", "locale.json",
        "snippets/python.json",
    ]

    @staticmethod
    def _extract_filenames_from_instruction(instruction: str) -> list[str]:
        """Extract filenames (with extensions) mentioned in the instruction text."""
        return re.findall(r'\b([\w.-]+\.\w{1,6})\b', instruction or "")

    def _inject_filesystem(self, snap) -> None:
        super()._inject_filesystem(snap)
        if platform.system() == "Darwin":
            config_dir = os.path.expanduser(
                "~/Library/Application Support/Code/User"
            )
        else:
            config_dir = os.path.expanduser("~/.config/Code/User")
        extra_files = []

        # Probe workspace root for files mentioned by name in the instruction
        probed_paths: set[str] = set()
        if self.task_instruction:
            fnames = self._extract_filenames_from_instruction(self.task_instruction)
            workspace = os.getcwd()
            for fname in fnames:
                # Check in CWD (fast, no walk)
                fpath = os.path.join(workspace, fname)
                if os.path.isfile(fpath) and fpath not in probed_paths:
                    probed_paths.add(fpath)
                    st = os.stat(fpath)
                    entry = {"path": fpath, "exists": True, "size": st.st_size,
                             "non_empty": st.st_size > 0, "mtime": st.st_mtime,
                             "content": None}
                    if st.st_size <= 50_000:
                        try:
                            entry["content"] = open(fpath, "r",
                                                    encoding="utf-8").read()
                        except OSError:
                            pass
                    extra_files.append(entry)
                # Also search in remapped fs root (for files placed by pass code)
                fs_root = _generic_fs_root()
                if fs_root and os.path.isdir(fs_root):
                    for dirpath, _, filenames in os.walk(fs_root):
                        if fname in filenames:
                            fpath = os.path.join(dirpath, fname)
                            if fpath not in probed_paths:
                                probed_paths.add(fpath)
                                st = os.stat(fpath)
                                entry = {"path": fpath, "exists": True,
                                         "size": st.st_size,
                                         "non_empty": st.st_size > 0,
                                         "mtime": st.st_mtime, "content": None}
                                if st.st_size <= 50_000:
                                    try:
                                        entry["content"] = open(
                                            fpath, "r", encoding="utf-8").read()
                                    except OSError:
                                        pass
                                extra_files.append(entry)
                            break

        for fname in self._VSCODE_CONFIG_FILES:
            fpath = os.path.join(config_dir, fname)
            entry = {"path": fpath, "exists": False, "size": 0,
                     "non_empty": False, "mtime": None, "content": None}
            if os.path.isfile(fpath):
                st = os.stat(fpath)
                entry["exists"] = True
                entry["size"] = st.st_size
                entry["non_empty"] = st.st_size > 0
                entry["mtime"] = st.st_mtime
                if st.st_size <= 50_000:
                    try:
                        with open(fpath, "r", encoding="utf-8") as f:
                            entry["content"] = f.read()
                    except OSError:
                        pass
            extra_files.append(entry)
        if "filesystem" not in snap.state:
            snap.state["filesystem"] = {"files": extra_files}
        else:
            snap.state["filesystem"].setdefault("files", []).extend(extra_files)
        # parsed User settings.json as a dict for easy verifier access
        sp = self._settings_json_path()
        if os.path.isfile(sp):
            try:
                with open(sp) as fh:
                    snap.state["vscode_settings"] = _json.load(fh)
            except (_json.JSONDecodeError, OSError):
                snap.state["vscode_settings"] = {}
        else:
            snap.state["vscode_settings"] = {}
        # installed extensions (directory names in ~/.vscode/extensions)
        ext_dir = self._extensions_dir()
        installed = []
        if os.path.isdir(ext_dir):
            installed = sorted(
                d for d in os.listdir(ext_dir)
                if os.path.isdir(os.path.join(ext_dir, d))
                and not d.startswith(".")
            )
        snap.state.setdefault("extensions", {})
        snap.state["extensions"]["installed"] = installed
        snap.state["extensions"]["installed_count"] = len(installed)

    # ── pass code execution ───────────────────────────────────────────────────

    def _env_with_code(self) -> dict:
        """Return os.environ with VS Code bin dir prepended to PATH."""
        code = _code_bin()
        env = os.environ.copy()
        env["PATH"] = os.path.dirname(code) + os.pathsep + env.get("PATH", "")
        env["VSCODE_BIN"] = code
        return env

    def _execute_pass(self, adapter, pass_code: str) -> dict:
        """Run PASS code as a Python subprocess; VS Code detects file changes automatically.

        If the pass code restarts VS Code (kills + relaunches), the adapter's
        CDP connection becomes stale. We detect this and reconnect so the
        pipeline can capture PASS state from the new instance.
        """
        if "__LOAD_SOURCE__" in pass_code:
            self._load_source(adapter)
        try:
            with tempfile.NamedTemporaryFile(
                mode="w", suffix=".py", delete=False, encoding="utf-8"
            ) as f:
                f.write(pass_code)
                tmp = f.name
            result = subprocess.run(
                ["python3", tmp],
                capture_output=True, text=True, timeout=60,
                env=self._env_with_code(),
            )
            os.unlink(tmp)
            time.sleep(1.5)
            # Detect stale CDP connection and reconnect with readiness poll
            needs_reconnect = not adapter.is_alive()
            if not needs_reconnect:
                try:
                    adapter._cdp.evaluate("1", timeout=3.0)
                except Exception:
                    needs_reconnect = True
            if needs_reconnect:
                adapter.close()
                for attempt in range(20):
                    time.sleep(2)
                    try:
                        adapter.connect()
                        adapter._cdp.evaluate("document.title", timeout=5.0)
                        break
                    except Exception:
                        try:
                            adapter.close()
                        except Exception:
                            pass
                else:
                    return {"ok": False, "error": "adapter reconnect failed after 40s"}
            if result.returncode == 0:
                return {"ok": True, "stdout": result.stdout}
            return {"ok": False, "error": (result.stderr or result.stdout)[:400]}
        except subprocess.TimeoutExpired:
            return {"ok": False, "error": "pass code timed out after 60s"}
        except Exception as e:
            return {"ok": False, "error": str(e)}

