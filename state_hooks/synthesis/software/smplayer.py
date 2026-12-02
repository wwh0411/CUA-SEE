"""SMPlayer synthesis adapter — connects to running SMPlayer via mpv IPC socket."""
from __future__ import annotations

import json
import time
from pathlib import Path

from .base import BaseSynthPipeline
from .registry import register
from ._generic_live import _write_text, _write_json, FileLock


@register("smplayer")
class SmplayerSynthPipeline(BaseSynthPipeline):

    def __init__(self, *args,
                 smplayer_socket: str | None = None,
                 smplayer_lock=None,
                 **kwargs):
        super().__init__(*args, **kwargs)
        self.smplayer_socket = smplayer_socket
        # SMPlayer has no TCP port (dynamic mpv unix socket); serialize all
        # concurrent runs on a single fixed cross-process lock.
        self.smplayer_lock = smplayer_lock or FileLock(0, "smplayer")

    def capture_pre(self, output_dir: Path, log=print) -> dict:
        """Snapshot the PRE state only (no commands). Writes PRE.json."""
        from contextlib import nullcontext
        states_dir = output_dir / "04_states"
        states_dir.mkdir(parents=True, exist_ok=True)
        errors: dict = {}
        pre_snap = None
        lk = self.smplayer_lock or nullcontext()
        with lk:
            try:
                from ...adapter.core.transports.mpv_ipc import MpvIpcClient
                from ...adapter.smplayer.adapter import SmplayerAdapter
                socket_path = self.smplayer_socket or MpvIpcClient.discover_smplayer_socket()
                if not socket_path:
                    raise RuntimeError("SMPlayer mpv socket not found")
                client = MpvIpcClient(socket_path).connect()
                adapter = SmplayerAdapter(socket_path=socket_path)
                adapter._client = client
                try:
                    pre_snap = adapter.snapshot()
                    _write_text(states_dir / "PRE.json", pre_snap.to_json(indent=2))
                    log("  [smplayer] PRE state captured")
                finally:
                    adapter.close()
            except Exception as e:
                errors["connection"] = str(e)
                log(f"  [smplayer] FAILED: {e}")
        return {"ok": not errors, "errors": errors, "pre": pre_snap}

    def inject_and_capture(self, pass_code: str, output_dir: Path,
                           log=print) -> dict:
        """Execute mpv IPC commands and capture state snapshots.

        pass_code: JSON string — list of {"property": str, "value": any} dicts.
        """
        from contextlib import nullcontext

        states_dir = output_dir / "04_states"
        states_dir.mkdir(parents=True, exist_ok=True)
        inject_errors: dict = {}
        pre_snap = None
        post_snap = None

        commands = _parse_commands(pass_code)

        lk = self.smplayer_lock or nullcontext()
        with lk:
            try:
                from ...adapter.core.transports.mpv_ipc import MpvIpcClient
                from ...adapter.smplayer.adapter import SmplayerAdapter

                socket_path = self.smplayer_socket
                if socket_path is None:
                    socket_path = MpvIpcClient.discover_smplayer_socket()
                if not socket_path:
                    raise RuntimeError("SMPlayer mpv socket not found")

                log(f"  [smplayer] socket: {socket_path}")
                client = MpvIpcClient(socket_path).connect()
                adapter = SmplayerAdapter(socket_path=socket_path)
                adapter._client = client

                try:
                    pre_snap = adapter.snapshot()
                    _write_text(states_dir / "PRE.json", pre_snap.to_json(indent=2))
                    log("  [smplayer] PRE state captured")

                    log(f"  [smplayer] applying {len(commands)} command(s)")
                    errs = _apply_commands(client, commands)
                    if errs:
                        inject_errors["PASS_code"] = "; ".join(errs)
                        log(f"  [smplayer] errors: {inject_errors['PASS_code'][:80]}")
                    else:
                        log("  [smplayer] commands applied")

                    time.sleep(0.15)
                    post_snap = adapter.snapshot()
                    _write_text(states_dir / "PASS.json", post_snap.to_json(indent=2))
                    log("  [smplayer] PASS state captured")
                finally:
                    adapter.close()
            except Exception as e:
                inject_errors["connection"] = str(e)
                log(f"  [smplayer] FAILED: {e}")

        if inject_errors:
            _write_json(output_dir / "04_inject_errors.json", inject_errors)
        else:
            _write_json(output_dir / "04_inject_errors.json", {})

        return {
            "ok": not inject_errors,
            "errors": inject_errors,
            "pre": pre_snap,
            "post": post_snap,
        }

    def run(self):
        raise NotImplementedError(
            "SmplayerSynthPipeline.run() has been removed. "
            "Use inject_and_capture() instead."
        )


def _parse_commands(text: str) -> list[dict]:
    if not text:
        return []
    try:
        data = json.loads(text.strip())
        if isinstance(data, list):
            return [c for c in data if isinstance(c, dict) and "property" in c]
        if isinstance(data, dict) and "commands" in data:
            return _parse_commands(json.dumps(data["commands"]))
    except Exception:
        pass
    return []


def _apply_commands(client, commands: list[dict]) -> list[str]:
    errors = []
    for cmd in commands:
        prop = cmd.get("property", "")
        val  = cmd.get("value")
        if not prop:
            continue
        try:
            result = client.set_property(prop, val)
            if result.get("error") not in ("success", None):
                errors.append(f"{prop}={val!r}: {result.get('error')}")
        except Exception as e:
            errors.append(f"{prop}={val!r}: {e}")
    return errors
