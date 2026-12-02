"""
OBS Studio adapter.

OBS Studio ships an `obs-websocket` plugin (built in since 28.0) that
listens on TCP port 4455 (default) using a JSON-over-WebSocket protocol
documented as `obs-websocket v5`. This adapter speaks that protocol via
`core/transports/obs_websocket.py`.

Per snapshot we run a handful of cheap requests:

  GetVersion             → OBS version, websocket version, RPC version
  GetStats               → CPU/mem stats, fps, dropped frames
  GetSceneList           → all scenes + current program/preview scene
  GetSceneItemList       → sources within the current program scene
  GetInputList           → all configured inputs (with kind)
  GetRecordStatus        → recording: active, output_path, duration
  GetStreamStatus        → streaming: active, bytes, duration
  GetVirtualCamStatus    → virtual camera: active
  GetStudioModeEnabled   → bool

obs-websocket allows passwordless connections if the user disabled auth in
the plugin settings; pass `password=` if not.
"""

from __future__ import annotations

from typing import ClassVar

from ..core.adapters.base import Adapter, AdapterError
from ..core.schema import CanonicalState, Meta
from ..core.transports.obs_websocket import ObsWsClient, ObsWsError


class ObsStudioAdapter(Adapter):
    software: ClassVar[str] = "obs-studio"

    def __init__(self, host: str = "127.0.0.1", port: int = 4455,
                 password: str | None = None):
        self.host = host
        self.port = port
        self.password = password
        self._client: ObsWsClient | None = None

    # ── lifecycle ─────────────────────────────────────────────────────────

    def connect(self) -> None:
        try:
            self._client = ObsWsClient(host=self.host, port=self.port,
                                       password=self.password).connect()
        except ObsWsError as e:
            raise AdapterError(str(e)) from e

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
        c = self._client
        probe_errors: list[str] = []

        def _safe(name: str, fn, default):
            try:
                return fn()
            except ObsWsError as e:
                probe_errors.append(f"{name}: {e}")
                return default

        version      = _safe("version",       lambda: c.request("GetVersion"),            {}) or {}
        stats        = _safe("stats",         lambda: c.request("GetStats"),              {}) or {}
        scene_list   = _safe("scenes",        lambda: c.request("GetSceneList"),          {}) or {}
        input_list   = _safe("inputs",        lambda: c.request("GetInputList"),          {}) or {}
        record       = _safe("record",        lambda: c.request("GetRecordStatus"),       {}) or {}
        stream       = _safe("stream",        lambda: c.request("GetStreamStatus"),       {}) or {}
        vcam         = _safe("virtual_cam",   lambda: c.request("GetVirtualCamStatus"),   {}) or {}
        studio_mode  = _safe("studio",        lambda: c.request("GetStudioModeEnabled"),  {}) or {}

        current_scene = scene_list.get("currentProgramSceneName")
        scene_items = []
        if current_scene:
            scene_items = (_safe(
                f"scene_items[{current_scene}]",
                lambda: c.request("GetSceneItemList", {"sceneName": current_scene}),
                {}) or {}).get("sceneItems") or []

        meta = Meta(
            software=self.software,
            app_version=version.get("obsVersion"),
            window_title=None,
            filename=record.get("outputPath"),
            modified=None,
        )

        state = {
            "app": {
                "obs_version":          version.get("obsVersion"),
                "websocket_version":    version.get("obsWebSocketVersion"),
                "platform":             version.get("platform"),
                "platform_description": version.get("platformDescription"),
                "rpc_version":          version.get("rpcVersion"),
                "studio_mode":          bool(studio_mode.get("studioModeEnabled")),
            },
            "stats": {
                "cpu_usage":          stats.get("cpuUsage"),
                "memory_usage":       stats.get("memoryUsage"),
                "available_disk_mb":  stats.get("availableDiskSpace"),
                "active_fps":         stats.get("activeFps"),
                "render_skipped":     stats.get("renderSkippedFrames"),
                "render_total":       stats.get("renderTotalFrames"),
                "output_skipped":     stats.get("outputSkippedFrames"),
                "output_total":       stats.get("outputTotalFrames"),
            },
            "scenes": {
                "current_program":  scene_list.get("currentProgramSceneName"),
                "current_preview":  scene_list.get("currentPreviewSceneName"),
                "scenes":           scene_list.get("scenes") or [],
                "current_items":    scene_items,
            },
            "inputs": input_list.get("inputs") or [],
            "recording": {
                "active":       bool(record.get("outputActive")),
                "paused":       bool(record.get("outputPaused")),
                "duration_ms":  record.get("outputDuration"),
                "output_path":  record.get("outputPath"),
                "bytes":        record.get("outputBytes"),
                "timecode":     record.get("outputTimecode"),
            },
            "streaming": {
                "active":          bool(stream.get("outputActive")),
                "reconnecting":    bool(stream.get("outputReconnecting")),
                "duration_ms":     stream.get("outputDuration"),
                "skipped_frames":  stream.get("outputSkippedFrames"),
                "total_frames":    stream.get("outputTotalFrames"),
            },
            "virtual_camera": {
                "active": bool(vcam.get("outputActive")),
            },
        }
        extra = {"probe_errors": probe_errors,
                 "host": self.host, "port": self.port}
        return CanonicalState.new(self.software, meta=meta, state=state,
                                  raw=None, extra=extra)
