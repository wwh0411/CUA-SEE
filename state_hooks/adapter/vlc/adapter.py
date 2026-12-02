"""
VLC adapter — HTTP REST interface (Lua HTTP server).

VLC exposes a built-in Lua HTTP server that responds with JSON on:
  GET /requests/status.json   — full playback + media info (always includecategories=true)
  GET /requests/playlist.json — playlist items

Launch VLC with:
  vlc --intf=http --http-password=vlc --http-host=127.0.0.1 --http-port=8080

macOS:
  /Applications/VLC.app/Contents/MacOS/VLC \\
      --intf=http --http-password=vlc --http-host=127.0.0.1 --http-port=8080

The HTTP interface uses HTTP Basic Auth: empty username + configured password.
Volume range: 0-256 (VLC internal; 256 ≈ 100%).
Times are in seconds (float); delays in microseconds (int).
"""

from __future__ import annotations

import base64
import json
import os
import platform
import shutil
import subprocess
import time
import urllib.error
import urllib.request
from typing import Any, ClassVar


_VLC_BIN_MACOS = "/Applications/VLC.app/Contents/MacOS/VLC"
_VLC_BIN_LINUX = "vlc"


def _vlc_bin() -> str:
    if platform.system() == "Darwin":
        return _VLC_BIN_MACOS
    return shutil.which("vlc") or _VLC_BIN_LINUX

from ..core.adapters.base import Adapter, AdapterError
from ..core.schema import CanonicalState, Meta


def _flatten_playlist(node: Any) -> list[dict]:
    """Recursively collect leaf items from VLC's nested playlist tree."""
    if not isinstance(node, dict):
        return []
    if node.get("type") == "leaf":
        return [node]
    leaves: list[dict] = []
    for child in node.get("children", []):
        # Skip "Media Library" node (id=2 by convention, but check name)
        if isinstance(child, dict) and child.get("name") == "Media Library":
            continue
        leaves.extend(_flatten_playlist(child))
    return leaves


_DEFAULT_HOST = "127.0.0.1"
_DEFAULT_PORT = 8080
_DEFAULT_PASSWORD = "vlc"
_TIMEOUT = 5.0


# Curated factory defaults for state-checkable VLC preferences.
#
# vlcrc only lists a key once it has been changed from its default, and VLC's
# HTTP interface does not expose the config tree — so a setting left at its
# factory value is simply absent from the snapshot. That makes "absent"
# ambiguous (default vs unobservable) and causes default-valued checkpoints to
# fail spuriously (e.g. "turn off Exit-at-playlist-end" when it is off by
# default). Merging these defaults makes `preferences` report the EFFECTIVE
# value, so off-by-default and explicitly-off read identically.
#
# Keyed by the BARE option name (the reader also stores bare aliases, and the
# catalog access pattern falls back to the bare key), so we avoid guessing the
# exact vlcrc section. Extend as new state-checkable prefs are catalogued.
_VLC_PREF_DEFAULTS: dict[str, Any] = {
    # interface / playback
    "intf":                     "qt",        # Interface module: qt (default) or skins2
    "skins2-last":              "",          # Path to last used skin file (skins2 interface)
    "play-and-exit":            0,           # Exit at playlist end (0 = stay open)
    "one-instance":             1,           # Single-instance mode
    "one-instance-when-started-from-file": 1, # Reuse instance for file launches
    "allow-multiple-instances": 0,           # Multiple VLC windows
    # recording
    "input-record-path":        "",          # Recordings dir (catalog mislabels 'record-path')
    # snapshots (frame grabs)
    "snapshot-path":            "",          # Snapshot save dir (empty -> Pictures)
    "snapshot-prefix":          "vlcsnap-",  # Snapshot filename prefix
    "snapshot-format":          "png",       # Snapshot format: png / jpg / tiff
    "snapshot-sequential":      0,           # Sequential numbering (1) vs timestamp (0)
    # audio
    "max-volume":               125,         # Max volume %
    "qt-max-volume":            125,         # Qt main volume control maximum %
    "aout-samplerate":          0,           # Forced output sample rate Hz (0 = auto/source)
    # video
    "video-wallpaper":          0,           # Use video as wallpaper
    "video-filter":             "",          # Active video filter chain (e.g. "transform")
    "transform-type":           "",          # Transform type: 90/180/270/hflip/vflip/transpose/anti-transpose
    "croppadd-croptop":         0,           # Crop pad top (Video Effects > Crop tab)
    "croppadd-cropbottom":      0,           # Crop pad bottom
    "croppadd-cropleft":        0,           # Crop pad left
    "croppadd-cropright":       0,           # Crop pad right
    # subtitles
    "sub-autodetect-file":      1,           # Auto-detect subtitle files (0=off, 1=on)
    # qt interface
    "qt-bgcone":                1,           # Splash screen cone icon
    "qt-minimal-view":          0,           # Minimal interface
    "qt-recentplay":            1,           # Remember recently played items
    # hotkeys
    "global-key-play-pause":    "",          # Global play/pause hotkey
    "key-play-pause":           "Space",     # Local play/pause hotkey
}


def _effective_preferences(explicit: dict[str, Any]) -> dict[str, Any]:
    """Merge `_VLC_PREF_DEFAULTS` under the explicitly-set vlcrc/plist values.

    Explicit values always win; only known keys that are entirely absent get
    their factory default. A key counts as explicit if present either as a bare
    key or under any ``section.key`` form. See `_VLC_PREF_DEFAULTS` for why this
    matters.
    """
    eff = dict(explicit)
    for key, default in _VLC_PREF_DEFAULTS.items():
        present = key in explicit or any(
            k.split(".", 1)[-1] == key for k in explicit
        )
        if not present:
            eff[key] = default
    return eff


def _vlcrc_candidates() -> list["pathlib.Path"]:
    """Ordered list of vlcrc paths to read, OS-aware. EARLIER entries win.

    The config file VLC actually uses differs by OS *and* by how VLC was
    installed — and on macOS there are TWO unrelated locations that do NOT sync:

      - native VLC.app (the .dmg from videolan.org):
            ~/Library/Preferences/org.videolan.vlc/vlcrc   ← VLC.app reads/writes this
      - Homebrew / MacPorts / flatpak VLC, and the synthesis `_set_preference`
        pseudo-command:
            ~/.config/vlc/vlcrc

    On Linux/Ubuntu (the deployment target) VLC uses ~/.config/vlc/vlcrc.

    We list the OS-native location FIRST so a checkpoint reads the file VLC is
    really using; the other is kept as a fallback so installs that use it still
    work. (See notes/vlc.md "vlcrc lives in different places per OS".)
    """
    import pathlib
    import platform

    home = pathlib.Path.home()
    config_vlcrc = home / ".config" / "vlc" / "vlcrc"
    if platform.system() == "Darwin":
        appstore_vlcrc = home / "Library" / "Preferences" / "org.videolan.vlc" / "vlcrc"
        return [appstore_vlcrc, config_vlcrc]
    return [config_vlcrc]


def _parse_vlcrc_ini(text: str, prefs: dict[str, Any]) -> None:
    """Parse vlcrc INI text into `prefs` (in place). Existing keys are NOT
    overwritten (setdefault), so callers can layer files by precedence."""
    import configparser

    parser = configparser.RawConfigParser(strict=False)
    # Native VLC.app's vlcrc starts with a UTF-8 BOM; left in place it makes the
    # first line unparseable and configparser aborts the WHOLE file. Strip it.
    if text.startswith("﻿"):
        text = text[1:]
    # vlcrc doesn't always have [DEFAULT]; add a sentinel section
    parser.read_string("[_root]\n" + text)
    for section in parser.sections():
        for key, val in parser.items(section):
            flat_key = key if section == "_root" else f"{section}.{key}"
            try:
                coerced: Any = int(val)
            except (ValueError, TypeError):
                coerced = val
            prefs.setdefault(flat_key, coerced)
            if section != "_root":
                prefs.setdefault(key, prefs[flat_key])


def _read_vlcrc() -> dict[str, Any]:
    """Read VLC preferences from the config file VLC actually uses for this OS.

    VLC loads EXACTLY ONE config file — it never merges several. So we read only
    the FIRST existing candidate from `_vlcrc_candidates()` (the one VLC really
    uses) and STOP. Layering the other candidates underneath would be a bug: a
    key that is absent or commented-out in the real file (e.g. `#input-record-path=`
    in the Library vlcrc → VLC shows it empty) would get silently filled from a
    GHOST file VLC ignores (e.g. a stale value left in ~/.config/vlc/vlcrc),
    producing a value the UI never shows and the user never set. Then the macOS
    plist is added as a supplementary source for keys not stored in vlcrc.
    Returns a flat dict mapping "section.key" → value plus bare-key aliases. Does
    NOT merge factory defaults — see `_effective_preferences`.
    """
    import pathlib
    import plistlib

    prefs: dict[str, Any] = {}

    for vlcrc in _vlcrc_candidates():
        if vlcrc.exists():
            try:
                _parse_vlcrc_ini(vlcrc.read_text(encoding="utf-8", errors="replace"), prefs)
            except Exception:
                pass
            break  # VLC uses one config file only; never layer ghost files under it

    # macOS plist (org.videolan.vlc.plist) holds a few keys not in vlcrc.
    plist_path = (
        pathlib.Path.home() / "Library" / "Preferences" / "org.videolan.vlc.plist"
    )
    if plist_path.exists():
        try:
            plist = plistlib.loads(plist_path.read_bytes())
            for k, v in plist.items():
                if isinstance(v, (bool, int, float, str)):
                    prefs.setdefault(k, v)
        except Exception:
            pass

    return prefs


class VLCAdapter(Adapter):
    software: ClassVar[str] = "vlc"

    def __init__(
        self,
        host: str = _DEFAULT_HOST,
        port: int = _DEFAULT_PORT,
        password: str = _DEFAULT_PASSWORD,
    ) -> None:
        self._base_url = f"http://{host}:{port}"
        self._auth_header = "Basic " + base64.b64encode(
            f":{password}".encode()
        ).decode()
        self._connected = False
        self._live_transport = False

    def launch_if_needed(self, source_file: str | None = None,
                         password: str = "vlc") -> None:
        """Launch VLC with HTTP interface if not already running."""
        if self._ping():
            return
        port = int(self._base_url.rsplit(":", 1)[-1])
        cmd = [
            _vlc_bin(),
            "--intf=http",
            f"--http-password={password}",
            "--http-host=127.0.0.1",
            f"--http-port={port}",
        ]
        if platform.system() == "Windows":
            cmd.append("--no-crashdump")
        if source_file:
            cmd.append(source_file)
        subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(20):
            time.sleep(1)
            if self._ping():
                return
        raise AdapterError(f"VLC did not start HTTP interface on {self._base_url} within 20s")

    def _ping(self) -> bool:
        try:
            self._get("/requests/status.json")
            return True
        except Exception:
            return False

    def connect(self) -> None:
        # Preference-oriented tasks remain verifiable after an agent closes or
        # restarts VLC without the HTTP interface: vlcrc is a supported offline
        # artifact.  Live playback checkpoints still fail normally because the
        # offline snapshot deliberately omits playback/media state.
        self._live_transport = self._ping()
        self._connected = True

    def is_alive(self) -> bool:
        if not self._connected or not self._live_transport:
            return False
        try:
            self._get("/requests/status.json")
            return True
        except Exception:
            return False

    def close(self) -> None:
        self._connected = False
        self._live_transport = False

    def _offline_preferences_snapshot(self, error: str) -> CanonicalState:
        """Return only the supported persisted preference surface.

        Do not synthesize live playback, playlist, media, or window state when
        the HTTP transport is unavailable.  Checkpoints requiring those fields
        receive missing values and fail semantically instead of turning the
        whole trajectory into an infrastructure error.
        """
        explicit_prefs = _read_vlcrc()
        preferences = _effective_preferences(explicit_prefs)
        return CanonicalState.new(
            self.software,
            meta=Meta(software=self.software),
            state={
                "preferences": preferences,
                "preferences_explicit": explicit_prefs,
            },
            extra={
                "probe_errors": [error],
                "transport": {
                    "http_available": False,
                    "mode": "offline_preferences",
                },
            },
        )

    def snapshot(self) -> CanonicalState:
        if not self._connected:
            raise AdapterError("not connected — call connect() first")
        if not self._live_transport:
            return self._offline_preferences_snapshot(
                f"VLC HTTP interface unavailable at {self._base_url}; "
                "captured persisted preferences only"
            )
        try:
            status = self._get("/requests/status.json")
            playlist = self._get("/requests/playlist.json")
        except (urllib.error.URLError, OSError, TimeoutError) as exc:
            self._live_transport = False
            return self._offline_preferences_snapshot(
                f"VLC HTTP request failed at {self._base_url}: {exc}; "
                "captured persisted preferences only"
            )

        probe_errors: list[str] = []

        # ── playback ──────────────────────────────────────────────────────────
        playback: dict[str, Any] = {
            "state":       status.get("state", "stopped"),
            "time":        status.get("time", 0),
            "position":    status.get("position", 0.0),
            "length":      status.get("length", 0),
            "rate":        status.get("rate", 1.0),
            "fullscreen":  bool(status.get("fullscreen", False)),
            "current_plid": status.get("currentplid"),
        }

        # ── audio ─────────────────────────────────────────────────────────────
        raw_filters = status.get("audiofilters") or {}
        audio_filters = [v for k, v in sorted(raw_filters.items()) if v]
        raw_volume = status.get("volume", 0)
        audio: dict[str, Any] = {
            "volume":  raw_volume,
            # mute is not a dedicated field in VLC HTTP API; derive from volume.
            # A "soft mute" (Ctrl+M) sets volume to 0 temporarily.
            "mute":    raw_volume == 0,
            "delay":   status.get("audiodelay", 0),
            "filters": audio_filters,
        }

        # ── video effects ─────────────────────────────────────────────────────
        ve = status.get("videoeffects") or {}
        video: dict[str, Any] = {
            "aspect_ratio": status.get("aspectratio", "default"),
            "effects": {
                "hue":        ve.get("hue", 0.0),
                "brightness": ve.get("brightness", 1.0),
                "contrast":   ve.get("contrast", 1.0),
                "saturation": ve.get("saturation", 1.0),
                "gamma":      ve.get("gamma", 1.0),
            },
        }

        # ── subtitle ──────────────────────────────────────────────────────────
        subtitle: dict[str, Any] = {
            "delay": status.get("subtitledelay", 0),
        }

        # ── equalizer ─────────────────────────────────────────────────────────
        eq_raw = status.get("equalizer") or {}
        raw_bands = eq_raw.get("bands")
        eq_enabled = raw_bands is not None
        # VLC JSON may return band keys as 'band id="0"' or plain "0"
        import re
        _BAND_RE = re.compile(r'band id="(\d+)"')
        norm_bands: dict[str, float] = {}
        if raw_bands and isinstance(raw_bands, dict):
            for k, v in raw_bands.items():
                m = _BAND_RE.match(k)
                norm_bands[m.group(1) if m else k] = v
        # VLC JSON may return presets as dict {'preset id="0"': "Flat", ...}
        _PRESET_RE = re.compile(r'preset id="(\d+)"')
        raw_presets = eq_raw.get("presets") or {}
        if isinstance(raw_presets, dict):
            preset_list = [name for _, name in sorted(
                ((int(_PRESET_RE.match(k).group(1)) if _PRESET_RE.match(k) else int(k), v)
                 for k, v in raw_presets.items()),
                key=lambda x: x[0])]
        elif isinstance(raw_presets, list):
            preset_list = raw_presets
        else:
            preset_list = []
        equalizer: dict[str, Any] = {
            "enabled":  eq_enabled,
            "preamp":   eq_raw.get("preamp", 0.0),
            "bands":    norm_bands,
            "presets":  preset_list,
        }

        # ── playlist ──────────────────────────────────────────────────────────
        # /requests/playlist.json returns a nested node tree (root → "Playlist"
        # node → leaf items). Flatten to the actual playable leaves only.
        pl_items = [
            {
                "id":       item.get("id"),
                "name":     item.get("name", ""),
                "uri":      item.get("uri", ""),
                "duration": item.get("duration", 0),
                "current":  item.get("current") == "current",
            }
            for item in _flatten_playlist(playlist)
        ]
        playlist_state: dict[str, Any] = {
            "random":  bool(status.get("random", False)),
            "loop":    bool(status.get("loop", False)),
            "repeat":  bool(status.get("repeat", False)),
            "items":   pl_items,
            "count":   len(pl_items),
        }

        # ── metadata + tracks from information.category ───────────────────────
        info = status.get("information") or {}
        categories = info.get("category") or {}
        meta_fields = categories.get("meta") or {}

        # Normalise known keys; also pass through any extras (VLC version-
        # dependent key names: some versions use "now_playing", others "nowplaying").
        _key_aliases = {
            "now_playing":  ["now_playing", "nowplaying"],
            "track_number": ["track_number", "tracknumber", "track"],
            "encoded_by":   ["encoded_by", "encodedby"],
        }
        def _mget(key: str) -> Any:
            for k in _key_aliases.get(key, [key]):
                if k in meta_fields:
                    return meta_fields[k]
            return None

        media_meta: dict[str, Any] = {
            "filename":     meta_fields.get("filename"),
            "title":        _mget("title"),
            "artist":       _mget("artist"),
            "album":        _mget("album"),
            "track_number": _mget("track_number"),
            "genre":        _mget("genre"),
            "date":         _mget("date"),
            "url":          _mget("url"),
            "description":  _mget("description"),
            "language":     _mget("language"),
            "now_playing":  _mget("now_playing"),
            "publisher":    _mget("publisher"),
            "encoded_by":   _mget("encoded_by"),
        }
        # Absorb any extra keys the current VLC version may add
        known = set(media_meta)
        for k, v in meta_fields.items():
            if k not in known:
                media_meta[k] = v

        # stream categories: "Audio stream X", "Video stream X", etc.
        stream_tracks: list[dict[str, Any]] = []
        for cat_name, cat_fields in categories.items():
            if cat_name == "meta" or not isinstance(cat_fields, dict):
                continue
            entry = {"category": cat_name}
            entry.update(cat_fields)
            stream_tracks.append(entry)

        # ── navigation (chapter / title) ──────────────────────────────────────
        navigation: dict[str, Any] = {
            "chapter":        info.get("chapter"),
            "title":          info.get("title"),
            "chapters_count": info.get("chapters_count"),
            "titles_count":   info.get("titles_count"),
        }

        # ── stats ─────────────────────────────────────────────────────────────
        raw_stats = status.get("stats") or {}
        stats: dict[str, Any] = {k: v for k, v in raw_stats.items()}

        # ── app ───────────────────────────────────────────────────────────────
        app: dict[str, Any] = {
            "version":     status.get("version"),
            "api_version": status.get("apiversion"),
            "seek_sec":    status.get("seek_sec"),
        }

        # current_plid is VLC's internal playlist ID (string, non-contiguous, -1 when idle)
        _plid = playback.get("current_plid")
        filename = meta_fields.get("filename") or (
            next((it["name"] for it in pl_items if str(it.get("id", "")) == str(_plid)), None)
            if pl_items and _plid and _plid > 0 else None
        )

        explicit_prefs = _read_vlcrc()
        preferences = _effective_preferences(explicit_prefs)

        return CanonicalState.new(
            self.software,
            meta=Meta(
                software=self.software,
                app_version=status.get("version"),
                filename=filename,
                window_title=media_meta.get("title"),
            ),
            state={
                "playback":    playback,
                "audio":       audio,
                "video":       video,
                "subtitle":    subtitle,
                "equalizer":   equalizer,
                "playlist":    playlist_state,
                "media_meta":  media_meta,
                "tracks":      stream_tracks,
                "navigation":  navigation,
                "stats":       stats,
                "app":         app,
                "preferences": preferences,        # effective: explicit ∪ factory defaults
                "preferences_explicit": explicit_prefs,  # only keys written to vlcrc/plist
            },
            extra={"probe_errors": probe_errors},
        )

    # ── internal ──────────────────────────────────────────────────────────────

    def command(self, cmd: str, **params) -> dict:
        """Send a VLC HTTP command. Returns the status JSON response."""
        query = f"command={cmd}"
        for k, v in params.items():
            query += f"&{k}={v}"
        raw = self._get(f"/requests/status.json?{query}")
        return {"ok": True, "response": raw}

    def _get(self, path: str) -> Any:
        req = urllib.request.Request(
            self._base_url + path,
            headers={"Authorization": self._auth_header},
        )
        with urllib.request.urlopen(req, timeout=_TIMEOUT) as resp:
            data = resp.read().decode()
            if not data:
                return {}
            try:
                return json.loads(data)
            except json.JSONDecodeError:
                return {}
