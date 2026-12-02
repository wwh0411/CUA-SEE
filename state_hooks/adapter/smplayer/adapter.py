"""
SMPlayer adapter — three-layer state extraction:

  Layer 1  mpv IPC socket  — playback / audio / video / subtitle / playlist
  Layer 2  X11 _NET_WM_STATE — accurate fullscreen / on-top / maximised
           (Qt manages these natively; mpv embedded-widget never sees them)
  Layer 3  smplayer.ini (configparser) — persistent preferences: skin, vo/ao
           driver, screenshot dir, language, subtitle settings, etc.
           Only written on "Apply" in prefs dialog so fullscreen_pref may lag;
           use the X11 value for live fullscreen.
"""

from __future__ import annotations

import configparser
import os
import subprocess
from typing import ClassVar

from ..core.adapters.base import Adapter, AdapterError
from ..core.schema import CanonicalState, Meta
from ..core.transports.mpv_ipc import MpvIpcClient, MpvIpcError


# Properties pulled on every snapshot. Grouped here for readability; the
# adapter then maps them into `state.<namespace>.*` so consumers can read by
# domain without knowing mpv's flat naming.
_PLAYBACK_PROPS = [
    "filename", "path", "media-title", "duration", "time-pos",
    "percent-pos", "pause", "core-idle", "eof-reached", "speed",
    "playback-time", "stream-pos",
]
_AUDIO_PROPS = [
    "volume", "mute", "ao-volume", "audio-delay", "aid", "audio-codec-name",
]
_VIDEO_PROPS = [
    "vid", "video-codec-name", "video-format", "width", "height",
    "video-aspect", "video-rotate", "deinterlace",
]
_SUB_PROPS = [
    "sid", "sub-visibility", "sub-delay", "sub-pos", "sub-file",
]
_PLAYLIST_PROPS = [
    "playlist", "playlist-pos", "playlist-pos-1", "playlist-count",
]
_WINDOW_PROPS = [
    "border", "window-scale", "osd-width", "osd-height",
    # "fullscreen" and "ontop" are Qt-managed, never sent to mpv IPC in
    # embedded mode — read from X11 _NET_WM_STATE instead (see _x11_window).
]


# ── Layer 2: window-state atoms (X11 or macOS) ───────────────────────────────

_WIN_UNKNOWN: dict[str, bool | None] = {
    "fullscreen": None,
    "above": None,
    "maximized": None,
}


def _x11_window(class_hint: str = "smplayer") -> dict[str, bool | None]:
    """X11: read _NET_WM_STATE via xdotool + xprop."""
    try:
        r = subprocess.run(
            ["xdotool", "search", "--class", class_hint],
            capture_output=True, text=True, timeout=3,
        )
        wids = [w for w in r.stdout.strip().split() if w]
        if not wids:
            return _WIN_UNKNOWN.copy()
        for wid in wids:
            r2 = subprocess.run(
                ["xprop", "-id", wid, "_NET_WM_STATE"],
                capture_output=True, text=True, timeout=3,
            )
            out = r2.stdout
            if "not found" in out or not out.strip():
                continue
            return {
                "fullscreen": "_NET_WM_STATE_FULLSCREEN"     in out,
                "above":      "_NET_WM_STATE_ABOVE"          in out,
                "maximized":  "_NET_WM_STATE_MAXIMIZED_VERT" in out,
            }
        return _WIN_UNKNOWN.copy()
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError):
        return _WIN_UNKNOWN.copy()


def _macos_window(app_name: str = "SMPlayer") -> dict[str, bool | None]:
    """macOS: query AXFullScreen via osascript (Accessibility API)."""
    script = (
        f'tell application "System Events" to '
        f'tell process "{app_name}" to '
        f'get value of attribute "AXFullScreen" of window 1'
    )
    try:
        r = subprocess.run(
            ["osascript", "-e", script],
            capture_output=True, text=True, timeout=5,
        )
        if r.returncode != 0 or not r.stdout.strip():
            return _WIN_UNKNOWN.copy()
        return {
            "fullscreen": r.stdout.strip().lower() == "true",
            "above":      None,   # no standard macOS equivalent
            "maximized":  None,
        }
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError):
        return _WIN_UNKNOWN.copy()


def _window_state() -> dict[str, bool | None]:
    """Dispatch to the right backend based on OS."""
    import platform
    if platform.system() == "Darwin":
        return _macos_window()
    return _x11_window()


# ── Layer 3: smplayer.ini preferences ────────────────────────────────────────

def _discover_ini_path() -> str | None:
    """Locate smplayer.ini following SMPlayer's Paths::configPath() logic."""
    xdg = os.environ.get("XDG_CONFIG_HOME")
    base = xdg if xdg else os.path.expanduser("~/.config")
    candidate = os.path.join(base, "smplayer", "smplayer.ini")
    return candidate if os.path.exists(candidate) else None


def _parse_ini(path: str) -> dict:
    """Parse smplayer.ini into a section-keyed dict of ALL preferences.

    Returns {section_name: {key: value, ...}, ...} so that any setting change
    made via the Preferences dialog shows up in the state diff.
    Values are kept as raw strings (as in the INI); evaluators can cast as needed.
    """
    cfg = configparser.RawConfigParser(strict=False)
    cfg.read(path, encoding="utf-8")
    return {
        section: dict(cfg.items(section))
        for section in cfg.sections()
    }


class SmplayerAdapter(Adapter):
    software: ClassVar[str] = "smplayer"

    def __init__(self, socket_path: str | None = None, *,
                 discover_pid: int | None = None):
        """If socket_path is None, auto-discover from SMPlayer's temp dir."""
        self.socket_path = socket_path
        self.discover_pid = discover_pid
        self._client: MpvIpcClient | None = None

    # ── lifecycle ─────────────────────────────────────────────────────────

    def connect(self) -> None:
        path = self.socket_path
        if path is None:
            path = MpvIpcClient.discover_smplayer_socket(self.discover_pid)
        if not path:
            raise AdapterError(
                "could not discover SMPlayer mpv socket; "
                "pass socket_path= or ensure SMPlayer is running")
        self.socket_path = path
        try:
            self._client = MpvIpcClient(path).connect()
        except MpvIpcError as e:
            raise AdapterError(str(e)) from e

    def _reconnect(self) -> None:
        """Re-discover and reconnect after SMPlayer restarts mpv (e.g. Apply in Prefs).

        SMPlayer kills and respawns mpv whenever certain settings change; the old
        socket disappears and a new one appears at a different path. We wait briefly
        for the new socket, then reconnect.
        """
        import time
        if self._client is not None:
            try:
                self._client.close()
            except Exception:
                pass
            self._client = None

        for _ in range(15):       # up to ~3s
            new_path = MpvIpcClient.discover_smplayer_socket(self.discover_pid)
            if new_path and new_path != self.socket_path:
                try:
                    self._client = MpvIpcClient(new_path).connect()
                    self.socket_path = new_path
                    return
                except MpvIpcError:
                    pass
            # socket path unchanged but process may have restarted — try it anyway
            if new_path:
                try:
                    self._client = MpvIpcClient(new_path).connect()
                    self.socket_path = new_path
                    return
                except MpvIpcError:
                    pass
            time.sleep(0.2)

        raise AdapterError("mpv did not reappear within 3s after settings change")

    def is_alive(self) -> bool:
        return self._client is not None and self._client.is_alive()

    def close(self) -> None:
        if self._client is not None:
            self._client.close()
            self._client = None

    # ── snapshot ──────────────────────────────────────────────────────────

    def snapshot(self) -> CanonicalState:
        if self._client is None:
            raise AdapterError("not connected — call connect() first")
        try:
            return self._snapshot_inner()
        except MpvIpcError as e:
            # Broken pipe / closed socket means SMPlayer restarted mpv
            # (happens when the user applies settings that require an mpv restart).
            if any(kw in str(e) for kw in ("Broken pipe", "EOF", "closed", "reset")):
                self._reconnect()
                return self._snapshot_inner()
            raise AdapterError(str(e)) from e

    def _snapshot_inner(self) -> CanonicalState:
        try:
            mpv_version = self._client.get_version()
        except MpvIpcError:
            mpv_version = None

        # Layer 1: mpv IPC — playback engine state (~30 props, <30ms on local socket)
        playback = self._client.get_properties(_PLAYBACK_PROPS)
        audio    = self._client.get_properties(_AUDIO_PROPS)
        video    = self._client.get_properties(_VIDEO_PROPS)
        subs     = self._client.get_properties(_SUB_PROPS)
        playlist = self._client.get_properties(_PLAYLIST_PROPS)
        window   = self._client.get_properties(_WINDOW_PROPS)

        track_list = self._client.get_property("track-list", []) or []
        metadata   = self._client.get_property("metadata", {}) or {}

        # Layer 2: window atoms — X11 on Linux, osascript on macOS
        x11 = _window_state()

        # Layer 3: smplayer.ini — persistent preferences
        ini_path = _discover_ini_path()
        prefs = _parse_ini(ini_path) if ini_path else {}

        meta = Meta(
            software=self.software,
            app_version=mpv_version,
            window_title=None,
            filename=playback.get("filename"),
            modified=None,
        )

        state = {
            "playback": {
                "filename":      playback.get("filename"),
                "path":          playback.get("path"),
                "media_title":   playback.get("media-title"),
                "duration":      playback.get("duration"),
                "time_pos":      playback.get("time-pos"),
                "percent_pos":   playback.get("percent-pos"),
                "paused":        playback.get("pause"),
                "core_idle":     playback.get("core-idle"),
                "eof_reached":   playback.get("eof-reached"),
                "speed":         playback.get("speed"),
                "playback_time": playback.get("playback-time"),
                "stream_pos":    playback.get("stream-pos"),
            },
            "audio": {
                "volume":    audio.get("volume"),
                "mute":      audio.get("mute"),
                "ao_volume": audio.get("ao-volume"),
                "delay":     audio.get("audio-delay"),
                "track_id":  audio.get("aid"),
                "codec":     audio.get("audio-codec-name"),
            },
            "video": {
                "track_id":    video.get("vid"),
                "codec":       video.get("video-codec-name"),
                "format":      video.get("video-format"),
                "width":       video.get("width"),
                "height":      video.get("height"),
                "aspect":      video.get("video-aspect"),
                "rotate":      video.get("video-rotate"),
                "deinterlace": video.get("deinterlace"),
            },
            "subtitle": {
                "track_id": subs.get("sid"),
                "visible":  subs.get("sub-visibility"),
                "delay":    subs.get("sub-delay"),
                "position": subs.get("sub-pos"),
                "file":     subs.get("sub-file"),
            },
            "playlist": {
                "entries":       playlist.get("playlist") or [],
                "pos":           playlist.get("playlist-pos"),
                "pos_one_based": playlist.get("playlist-pos-1"),
                "count":         playlist.get("playlist-count"),
            },
            "window": {
                # X11 atoms — accurate during the live session
                "fullscreen": x11["fullscreen"],
                "on_top":     x11["above"],
                "maximized":  x11["maximized"],
                # mpv widget properties (not Qt-managed, still reliable)
                "border":     window.get("border"),
                "scale":      window.get("window-scale"),
                "osd_width":  window.get("osd-width"),
                "osd_height": window.get("osd-height"),
            },
            "preferences": prefs,
            "tracks":      track_list,
            "metadata":    metadata,
        }

        return CanonicalState.new(
            self.software, meta=meta, state=state, raw=None,
            extra={"socket_path": self.socket_path, "ini_path": ini_path},
        )
