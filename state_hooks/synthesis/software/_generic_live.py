"""
Generic live-mode synthesis pipeline base.

Provides adapter interaction only: connect → open source → PRE snapshot →
execute pass code → PASS snapshot. No LLM calls, no verifier generation,
no revision loops — those are handled by the Claude skill.

Subclass and override:
  SOFTWARE        : str  — software name key
  DEFAULT_PORT    : int  — default adapter port
  _make_adapter() : returns a connected adapter
  _open_source()  : open the source file before PRE snapshot (optional)
  _execute_pass() : execute pass code in the running software
  _post_capture() : save extra artifacts after PASS snapshot (optional)
"""
from __future__ import annotations

import fcntl
import json
import os
import re
import time
from contextlib import nullcontext
from dataclasses import asdict
from pathlib import Path

from .base import BaseSynthPipeline
from ...adapter.core.filesystem import probe_filesystem, probe_directory, remap_path, _get_fs_root, _ABS_PATH_RE


def _remap_pass_code(code: str) -> str:
    """Replace absolute linux paths in pass code with local mapped paths.

    /home/user/Desktop/a.txt → <root>/home/user/Desktop/a.txt
    /tmp/scratch/b.txt       → <root>/tmp/scratch/b.txt

    Only active when SYNTH_FS_ROOT is set or running on macOS.
    On Ubuntu (production), this is a no-op.
    """
    fs_root = _get_fs_root()
    if not fs_root:
        return code
    Path(fs_root).mkdir(parents=True, exist_ok=True)

    def _replace(m: re.Match) -> str:
        original = m.group(1)
        return str(Path(fs_root) / original.lstrip("/"))

    return _ABS_PATH_RE.sub(_replace, code)


def _extract_fs_paths(instruction: str) -> list[str]:
    """Extract absolute file/directory paths from a task instruction.

    Handles paths with spaces (e.g. '/home/user/Desktop/Baby Justin Bieber.mp3')
    by looking for a file extension to terminate the match.
    """
    results = []
    # Paths with extension (handles spaces in filenames)
    for m in re.finditer(r'(/(?:home|tmp|root|var|usr|opt)/[^\n,;"\'\)]+?\.\w[\w-]{0,19})\b', instruction):
        results.append(m.group(1).rstrip(" .,;:"))
    # Bare directory paths (no extension) — allow parent dirs of existing file paths
    for m in re.finditer(r'(/(?:home|tmp|root|var|usr|opt)/\S+)', instruction):
        p = m.group(1).rstrip(" .,;:\"')")
        if p not in results and not any(p.startswith(r) for r in results):
            results.append(p)
    return results


class FileLock:
    """Cross-process file lock using fcntl.flock."""

    def __init__(self, port: int, software: str = "app"):
        self._path = Path(f"/tmp/synth_{software}_{port}.lock")

    def __enter__(self):
        self._f = self._path.open("w")
        fcntl.flock(self._f, fcntl.LOCK_EX)
        return self

    def __exit__(self, *exc):
        fcntl.flock(self._f, fcntl.LOCK_UN)
        self._f.close()


def _write_text(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def _write_json(path: Path, obj) -> None:
    def _default(o):
        if hasattr(o, "to_dict"): return o.to_dict()
        try: return asdict(o)
        except TypeError: return str(o)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2, default=_default),
                    encoding="utf-8")


class GenericLivePipeline(BaseSynthPipeline):
    SOFTWARE     : str = ""
    DEFAULT_PORT : int = 0

    def __init__(self, *args,
                 app_port: int | None = None,
                 app_lock=None,
                 source_file_path: str | None = None,
                 pass_code_lang: str = "python",
                 preload_source: bool = True,
                 **kwargs):
        super().__init__(*args, **kwargs)
        self.app_port         = app_port if app_port is not None else self.DEFAULT_PORT
        # Every live pipeline is serialized by default: concurrent runs that
        # connect to the SAME instance ((software, port) → one lock file) must
        # not interleave their PRE→pass→PASS transactions. Different instances
        # get different lock files and stay parallel. Subclasses need not wire
        # this; pass an explicit app_lock only to override.
        self.app_lock         = app_lock if app_lock is not None else \
            FileLock(self.app_port or self.DEFAULT_PORT, self.SOFTWARE or "app")
        self.source_file_path = source_file_path
        self.pass_code_lang   = pass_code_lang
        # preload_source=True  → file is part of the initial state: _load_source
        #   runs before the PRE snapshot (task assumes the file already open).
        # preload_source=False → opening the file IS the task action: the PRE
        #   snapshot is taken clean (no file) and pass code opens it via the
        #   _load_source pseudo-command, so playback/file checkpoints discriminate.
        self.preload_source   = preload_source

    # ── override in subclass ─────────────────────────────────────────────────

    def _make_adapter(self):
        raise NotImplementedError

    def _launch_app(self) -> None:
        pass

    def _reset_state(self, adapter) -> dict:
        """Clear leftover state from a previous task (close docs, empty playlist,
        reset toggles, blank canvas...). ALWAYS runs before the PRE snapshot so
        PRE is clean and deterministic. Override per software; default no-op."""
        return {"ok": True}

    def _load_source(self, adapter) -> dict:
        """Open/load the task's source file — the file-opening interface.

        Called by the Load-Initial-State stage when the file is part of the
        task's expected initial state (preload), AND exposed to pass code (via
        a per-software pseudo-command) when opening the file is itself the task
        action. Override per software; default no-op."""
        return {"ok": True}

    def _open_source(self, adapter) -> dict:
        """Back-compat orchestrator: reset, then load (preload=True ordering).

        The PRE-timing-aware flow calls _reset_state / _load_source directly;
        this keeps any direct _open_source callers working unchanged."""
        r = self._reset_state(adapter)
        if not r.get("ok", True):
            return r
        return self._load_source(adapter)

    def _execute_pass(self, adapter, pass_code: str) -> dict:
        raise NotImplementedError

    def _post_capture(self, adapter, states_dir: Path, label: str = "PASS") -> None:
        pass

    # ── filesystem probe ──────────────────────────────────────────────────────

    def _inject_filesystem(self, snap) -> None:
        """Extract paths from task instruction and probe them into the snapshot."""
        if not self.task_instruction:
            return
        paths = _extract_fs_paths(self.task_instruction)
        if not paths:
            return
        fs_state = probe_filesystem(paths, include_content=True)
        seen_dirs: set[str] = set()
        for p in paths:
            local_p = remap_path(p)
            if os.path.isdir(local_p):
                if p not in seen_dirs:
                    seen_dirs.add(p)
                    dir_state = probe_directory(p, pattern="*", recursive=False,
                                                include_content=True)
                    for f_entry in dir_state.get("files", []):
                        entry = {
                            "path": f_entry["path"],
                            "exists": True,
                            "size": f_entry.get("size", 0),
                            "non_empty": f_entry.get("non_empty", False),
                            "mtime": None,
                        }
                        if "content" in f_entry:
                            entry["content"] = f_entry["content"]
                        fs_state["files"].append(entry)
            elif any(c in os.path.basename(p) for c in ('*', '?', '[')):
                parent = str(Path(p).parent)
                glob_pattern = os.path.basename(p)
                local_parent = remap_path(parent)
                if os.path.isdir(local_parent) and parent not in seen_dirs:
                    dir_state = probe_directory(parent, pattern=glob_pattern,
                                                recursive=False, include_content=True)
                    for f_entry in dir_state.get("files", []):
                        entry = {
                            "path": f_entry["path"],
                            "exists": True,
                            "size": f_entry.get("size", 0),
                            "non_empty": f_entry.get("non_empty", False),
                            "mtime": None,
                        }
                        if "content" in f_entry:
                            entry["content"] = f_entry["content"]
                        fs_state["files"].append(entry)
        snap.state["filesystem"] = fs_state

    # ── core: inject and capture ─────────────────────────────────────────────

    _ENV_RETRY_ERRORS = ("timeout", "502", "Connection reset", "Connection refused",
                         "URLError", "OSError", "BrokenPipeError", "EOFError")

    def _is_env_error(self, errors: dict) -> bool:
        """Return True if all errors look like environment/connection issues
        (worth retrying), not code bugs."""
        for key, msg in errors.items():
            if key == "connection":
                return True
            if key == "open_source":
                return True
            if key == "PASS_code":
                if any(sig in msg for sig in self._ENV_RETRY_ERRORS):
                    return True
                return False
        return False

    def _establish_initial_state(self, adapter, errors: dict, log=print) -> None:
        """Bring the app to the task's expected initial state BEFORE the PRE snapshot.

        Always resets leftover state (so PRE is clean). Loads the source file only
        when it belongs to the initial state (preload_source=True). When
        preload_source=False, opening the file IS the task — it is left for pass
        code (via the _load_source pseudo-command), so PRE stays clean and the
        file/playback checkpoints actually discriminate PRE from PASS."""
        r = self._reset_state(adapter)
        if not r.get("ok", True):
            errors["reset_state"] = r.get("error", "")
            log(f"  [app] reset FAILED: {r.get('error','')[:80]}")
        if self.preload_source:
            r = self._load_source(adapter)
            if self.source_file_path and not r.get("ok"):
                errors["open_source"] = r.get("error", "")
                log(f"  [app] source open FAILED: {r.get('error','')[:80]}")
            elif self.source_file_path:
                log("  [app] source preloaded into initial state")
        elif self.source_file_path:
            log("  [app] source NOT preloaded — opening it is a task action (pass code)")

    def capture_pre(self, output_dir: Path, log=print) -> dict:
        """Connect, open the source file, and snapshot the PRE state only.

        Used before pass-code generation so the pass-agent can see the starting
        state (important for toggle-style commands). Writes PRE.json.

        Returns: {"ok": bool, "errors": dict, "pre": CanonicalState|None}
        """
        states_dir = output_dir / "04_states"
        states_dir.mkdir(parents=True, exist_ok=True)
        errors: dict = {}
        pre_snap = None

        lk = self.app_lock or nullcontext()
        with lk:
            try:
                self._launch_app()
                adapter = self._make_adapter()
                try:
                    self._establish_initial_state(adapter, errors, log)
                    pre_snap = adapter.snapshot()
                    self._inject_filesystem(pre_snap)
                    _write_text(states_dir / "PRE.json", pre_snap.to_json(indent=2))
                    log("  [app] PRE state captured")
                finally:
                    adapter.close()
            except Exception as e:
                errors["connection"] = str(e)
                log(f"  [app] FAILED: {e}")

        return {"ok": not errors, "errors": errors, "pre": pre_snap}

    def inject_and_capture(self, pass_code: str, output_dir: Path,
                           log=print) -> dict:
        """Connect to the running software, execute pass_code, capture states.

        Retries once automatically on environment errors (connection, timeout).
        Does NOT retry on code errors (NameError, SyntaxError, etc.).

        Writes:
          output_dir/04_states/PRE.json
          output_dir/04_states/PASS.json
          output_dir/04_inject_errors.json

        Returns: {"ok": bool, "errors": dict, "pre": CanonicalState|None,
                  "post": CanonicalState|None}
        """
        pass_code = _remap_pass_code(pass_code)
        result = self._do_inject(pass_code, output_dir, log)

        if not result["ok"] and self._is_env_error(result["errors"]):
            log("  [app] environment error — retrying in 5s...")
            time.sleep(5)
            result = self._do_inject(pass_code, output_dir, log)

        if result["errors"]:
            _write_json(output_dir / "04_inject_errors.json", result["errors"])
        else:
            _write_json(output_dir / "04_inject_errors.json", {})

        return result

    def _do_inject(self, pass_code: str, output_dir: Path,
                   log=print) -> dict:
        states_dir = output_dir / "04_states"
        states_dir.mkdir(parents=True, exist_ok=True)
        inject_errors: dict = {}
        pre_snap = None
        post_snap = None

        lk = self.app_lock or nullcontext()
        with lk:
            try:
                self._launch_app()
                adapter = self._make_adapter()
                try:
                    self._establish_initial_state(adapter, inject_errors, log)

                    pre_snap = adapter.snapshot()
                    self._inject_filesystem(pre_snap)
                    _write_text(states_dir / "PRE.json", pre_snap.to_json(indent=2))
                    log("  [app] PRE state captured")

                    r = self._execute_pass(adapter, pass_code)
                    if r.get("ok"):
                        log("  [app] PASS code executed")
                    else:
                        log(f"  [app] PASS code FAILED: {r.get('error','')[:80]}")
                        inject_errors["PASS_code"] = r.get("error", "")

                    time.sleep(0.3)
                    post_snap = adapter.snapshot()
                    self._inject_filesystem(post_snap)
                    _write_text(states_dir / "PASS.json", post_snap.to_json(indent=2))
                    log("  [app] PASS state captured")

                    self._post_capture(adapter, states_dir, "PASS")
                finally:
                    adapter.close()
            except Exception as e:
                inject_errors["connection"] = str(e)
                log(f"  [app] FAILED: {e}")

        return {
            "ok": not inject_errors,
            "errors": inject_errors,
            "pre": pre_snap,
            "post": post_snap,
        }

    # ── legacy compatibility ─────────────────────────────────────────────────

    def run(self):
        raise NotImplementedError(
            "GenericLivePipeline.run() has been removed. "
            "Use inject_and_capture(pass_code, output_dir) instead. "
            "The old full-pipeline run() is archived in old_synth_runs/pipeline_code/."
        )
