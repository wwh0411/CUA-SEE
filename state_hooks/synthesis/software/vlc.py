"""VLC synthesis pipeline — HTTP REST commands."""
from __future__ import annotations
import glob
import json
import os
import pathlib
import platform
import re
import time
from .registry import register
from ._generic_live import GenericLivePipeline


def _set_vlcrc_preference(section: str, key: str, value: str) -> None:
    """Set a preference in the vlcrc the adapter actually READS (OS-aware).

    Must target the same file `_read_vlcrc` reads first, or the write is a no-op
    the adapter never sees (and, on macOS native VLC.app, a file VLC ignores).
    `_vlcrc_candidates()` returns OS-native first (macOS:
    ~/Library/Preferences/org.videolan.vlc/vlcrc, Linux: ~/.config/vlc/vlcrc);
    we write the first existing candidate = the one whose value wins on read,
    else create the OS-native one. See notes/vlc.md "vlcrc lives in DIFFERENT
    places per OS".
    """
    from ...adapter.vlc.adapter import _vlcrc_candidates
    candidates = _vlcrc_candidates()
    vlcrc = next((p for p in candidates if p.exists()), candidates[0])

    if vlcrc.exists():
        content = vlcrc.read_text(encoding="utf-8", errors="replace")
        section_pat = rf"^\[{re.escape(section)}\]"
        if re.search(section_pat, content, re.MULTILINE):
            key_pat = rf"^#?{re.escape(key)}\s*=.*$"
            if re.search(key_pat, content, re.MULTILINE):
                content = re.sub(key_pat, f"{key}={value}", content, flags=re.MULTILINE)
            else:
                content = re.sub(
                    section_pat + r"(.*?)$",
                    rf"[{section}]\1\n{key}={value}",
                    content, count=1, flags=re.MULTILINE)
        else:
            content = content.rstrip("\n") + f"\n\n[{section}]\n{key}={value}\n"
        vlcrc.write_text(content, encoding="utf-8")
    else:
        vlcrc.parent.mkdir(parents=True, exist_ok=True)
        vlcrc.write_text(f"[{section}]\n{key}={value}\n", encoding="utf-8")


@register("vlc")
class VLCSynthPipeline(GenericLivePipeline):
    SOFTWARE     = "vlc"
    DEFAULT_PORT = 8080

    def __init__(self, *args, vlc_password: str = "vlc", **kwargs):
        kwargs.setdefault("pass_code_lang", "json")
        super().__init__(*args, **kwargs)
        self.vlc_password = vlc_password

    def _launch_app(self) -> None:
        from ...adapter.vlc.adapter import VLCAdapter
        VLCAdapter(port=self.app_port, password=self.vlc_password).launch_if_needed(
            source_file=self.source_file_path, password=self.vlc_password)

    def _make_adapter(self):
        from ...adapter.vlc.adapter import VLCAdapter
        a = VLCAdapter(port=self.app_port, password=self.vlc_password)
        a.connect()
        return a

    def _reset_state(self, adapter) -> dict:
        # Stop current media and clear playlist so previous task's state doesn't leak
        adapter.command("pl_stop")
        adapter.command("pl_empty")
        # Clean old snapshot/recording files so filesystem checkpoints aren't trivially true
        self._clean_snapshots(adapter)
        self._clean_recordings(adapter)
        # Reset toggle flags to known state (all off) so pass code toggles work predictably
        import urllib.request, json as _json, base64
        try:
            req = urllib.request.Request(
                f"http://127.0.0.1:{self.app_port}/requests/status.json",
                headers={"Authorization": "Basic " + base64.b64encode(f":{self.vlc_password}".encode()).decode()})
            with urllib.request.urlopen(req, timeout=5) as resp:
                st = _json.loads(resp.read())
            if st.get("random", False):
                adapter.command("pl_random")
            if st.get("repeat", False):
                adapter.command("pl_repeat")
            if st.get("loop", False):
                adapter.command("pl_loop")
        except Exception:
            pass
        # Reset volume to 100% (256) so volume checkpoints are discriminating
        try:
            adapter.command("volume", val="256")
        except Exception:
            pass
        # Reset equalizer to flat state so band checkpoints are discriminating
        try:
            adapter.command("enableeq", val="0")
            time.sleep(0.2)
            for band in range(10):
                adapter.command("equalizer", band=str(band), val="0")
                time.sleep(0.05)
            adapter.command("preamp", val="0")
            time.sleep(0.2)
        except Exception:
            pass
        return {"ok": True}

    def _load_source(self, adapter) -> dict:
        """Open and play the source file. The file-opening interface — used by the
        Load-Initial-State stage (preload) and by pass code's `_load_source`
        pseudo-command (when opening is the task action)."""
        if self.source_file_path:
            import urllib.parse
            from pathlib import Path
            file_url = urllib.parse.quote(Path(self.source_file_path).resolve().as_uri(), safe=":/?")
            return adapter.command("in_play", input=file_url)
        return {"ok": True}

    def _clean_snapshots(self, adapter) -> None:
        """Remove old VLC snapshot files so the checkpoint is discriminating."""
        from ...adapter.vlc.adapter import _vlcrc_candidates, _parse_vlcrc_ini
        prefs: dict = {}
        for p in _vlcrc_candidates():
            if p.exists():
                _parse_vlcrc_ini(
                    p.read_text(encoding="utf-8", errors="replace"), prefs)
                break
        snap_path = prefs.get("core.snapshot-path",
                              prefs.get("snapshot-path", ""))
        snap_prefix = prefs.get("core.snapshot-prefix",
                                prefs.get("snapshot-prefix", "vlcsnap-"))
        if not snap_path:
            snap_path = (os.path.expanduser("~/Desktop")
                         if platform.system() == "Darwin"
                         else os.path.expanduser("~/Pictures"))
        if not os.path.isdir(snap_path):
            return
        exts = (".png", ".jpg", ".jpeg", ".tiff")
        for name in os.listdir(snap_path):
            if name.startswith(snap_prefix) and name.lower().endswith(exts):
                try:
                    os.remove(os.path.join(snap_path, name))
                except OSError:
                    pass

    def _clean_recordings(self, adapter) -> None:
        """Remove old VLC recording files so the checkpoint is discriminating."""
        from ...adapter.vlc.adapter import _vlcrc_candidates, _parse_vlcrc_ini
        prefs: dict = {}
        for p in _vlcrc_candidates():
            if p.exists():
                _parse_vlcrc_ini(
                    p.read_text(encoding="utf-8", errors="replace"), prefs)
                break
        rec_path = prefs.get("core.input-record-path",
                             prefs.get("input-record-path", ""))
        if not rec_path:
            rec_path = os.path.expanduser("~")
        if not os.path.isdir(rec_path):
            return
        rec_exts = (".mp4", ".mkv", ".avi", ".ts", ".webm", ".ogg", ".mp3")
        for name in os.listdir(rec_path):
            if name.startswith("vlc-record-") and name.lower().endswith(rec_exts):
                try:
                    os.remove(os.path.join(rec_path, name))
                except OSError:
                    pass

    def _inject_filesystem(self, snap) -> None:
        """Extend base to also probe VLC snapshot and recording directories."""
        super()._inject_filesystem(snap)
        prefs = snap.state.get("preferences", {})
        fs = snap.state.setdefault("filesystem", {"files": []})
        known = {f.get("path", "") for f in fs["files"]}

        # Probe snapshot directory
        snap_path = prefs.get("core.snapshot-path",
                              prefs.get("snapshot-path", ""))
        snap_prefix = prefs.get("core.snapshot-prefix",
                                prefs.get("snapshot-prefix", "vlcsnap-"))
        if not snap_path:
            snap_path = (os.path.expanduser("~/Desktop")
                         if platform.system() == "Darwin"
                         else os.path.expanduser("~/Pictures"))
        if os.path.isdir(snap_path):
            exts = (".png", ".jpg", ".jpeg", ".tiff")
            for name in sorted(os.listdir(snap_path)):
                if name.startswith(snap_prefix) and name.lower().endswith(exts):
                    full = os.path.join(snap_path, name)
                    if full in known:
                        continue
                    try:
                        st = os.stat(full)
                        fs["files"].append({
                            "path": full,
                            "exists": True,
                            "size": st.st_size,
                            "non_empty": st.st_size > 0,
                            "mtime": st.st_mtime,
                            "content": None,
                        })
                        known.add(full)
                    except OSError:
                        pass

        # Probe recording directory for vlc-record-* files
        rec_path = prefs.get("core.input-record-path",
                             prefs.get("input-record-path", ""))
        if not rec_path:
            rec_path = os.path.expanduser("~")
        if os.path.isdir(rec_path):
            rec_exts = (".mp4", ".mkv", ".avi", ".ts", ".webm", ".ogg", ".mp3")
            for name in sorted(os.listdir(rec_path)):
                if name.startswith("vlc-record-") and name.lower().endswith(rec_exts):
                    full = os.path.join(rec_path, name)
                    if full in known:
                        continue
                    try:
                        st = os.stat(full)
                        fs["files"].append({
                            "path": full,
                            "exists": True,
                            "size": st.st_size,
                            "non_empty": st.st_size > 0,
                            "mtime": st.st_mtime,
                            "content": None,
                        })
                        known.add(full)
                    except OSError:
                        pass

    def _execute_pass(self, adapter, pass_code: str) -> dict:
        """Execute a JSON list of VLC commands.

        Supports HTTP API commands and pseudo-commands:
        - {"command": "_load_source"}
          → open & play the task's source file (for preload=False tasks where
            opening the file is itself the task action)
        - {"command": "_set_preference", "section": "qt", "key": "qt-bgcone", "value": "0"}
          → writes to vlcrc directly
        - {"command": "_vlc_convert", "input": "/path/in", "output": "/path/out",
           "acodec": "mp3", "ab": 192}
          → converts media via VLC CLI (headless)
        """
        try:
            commands = json.loads(pass_code)
            if not isinstance(commands, list):
                commands = [commands]
            for cmd in commands:
                cmd = dict(cmd)
                name = cmd.pop("command", None)
                if not name:
                    continue
                if name == "_sleep":
                    time.sleep(float(cmd.get("seconds", 1)))
                    continue
                elif name == "_load_source":
                    # Open & play the task's source file (preload=False tasks:
                    # opening the file IS the task action, done here in pass code).
                    self._load_source(adapter)
                elif name == "_set_preference":
                    _set_vlcrc_preference(
                        section=cmd.get("section", "core"),
                        key=cmd["key"],
                        value=str(cmd["value"]))
                elif name == "_vlc_convert":
                    self._convert_media(cmd)
                else:
                    adapter.command(name, **cmd)
                time.sleep(0.2)
            return {"ok": True}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def _convert_media(self, params: dict) -> None:
        """Convert media file using ffmpeg (avoids VLC single-instance conflicts).

        Paths in params are already remapped by _remap_pass_code — do NOT remap again.
        When input and output share the same extension and no explicit codec is
        requested, uses ``-c copy`` (stream copy) for a lossless, fast remux.
        """
        import shutil, subprocess

        input_path = params["input"]
        output_path = params["output"]
        acodec = params.get("acodec")
        vcodec = params.get("vcodec")
        ab = params.get("ab", 192)

        pathlib.Path(output_path).parent.mkdir(parents=True, exist_ok=True)

        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg:
            raise FileNotFoundError("ffmpeg not found — install it for media conversion")

        in_ext = pathlib.Path(input_path).suffix.lower()
        out_ext = pathlib.Path(output_path).suffix.lower()
        same_format = in_ext == out_ext

        if same_format and acodec is None and vcodec is None:
            cmd = [ffmpeg, "-i", input_path, "-c", "copy", "-y", output_path]
        elif acodec is not None:
            codec = "libmp3lame" if acodec == "mp3" else acodec
            cmd = [ffmpeg, "-i", input_path, "-vn",
                   "-acodec", codec, "-ab", f"{ab}k", "-y", output_path]
        else:
            cmd = [ffmpeg, "-i", input_path, "-y", output_path]

        subprocess.run(
            cmd, timeout=120, check=True,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )

