# OBS Studio State Catalog

OBS Studio (28+) ships the `obs-websocket` plugin built in. It listens on
TCP port 4455 by default and speaks a JSON-over-WebSocket protocol
("obs-websocket v5"). When auth is enabled the server challenges the client
with `Hello.authentication`; the transport
(`core/transports/obs_websocket.py`) computes the required SHA256-based
response.

Per snapshot the adapter runs a small batch of cheap requests:
`GetVersion`, `GetStats`, `GetSceneList`, `GetSceneItemList` (current
scene), `GetInputList`, `GetRecordStatus`, `GetStreamStatus`,
`GetVirtualCamStatus`, `GetStudioModeEnabled`. Each is wrapped in `_safe`
so a single failure (e.g. user revoked permission for one request type)
ends up in `extra.probe_errors` instead of sinking the whole snapshot.

---

## Snapshot shape

```
CanonicalState
├── meta
│   ├── software : "obs-studio"
│   ├── app_version : str             from GetVersion.obsVersion
│   ├── window_title : null
│   ├── filename : recording.output_path   (when actively recording)
│   └── modified : null
├── state
│   ├── app         : { obs_version, websocket_version, platform, rpc_version, studio_mode }
│   ├── stats       : { cpu_usage, memory_usage, active_fps, frames ... }
│   ├── scenes      : { current_program, current_preview, scenes[], current_items[] }
│   ├── inputs      : [ { inputName, inputKind, ... } ]
│   ├── recording   : { active, paused, duration_ms, output_path, bytes }
│   ├── streaming   : { active, reconnecting, duration_ms, skipped_frames }
│   └── virtual_camera : { active }
├── raw  : null                       OBS persists collections/scenes to .json on disk
└── extra
    ├── host : str
    ├── port : int
    └── probe_errors : [str]
```

## `state.app`

| Field                  | Source                              | Notes |
|------------------------|--------------------------------------|-------|
| `obs_version`          | `GetVersion.obsVersion`             | e.g. "30.1.2" |
| `websocket_version`    | `GetVersion.obsWebSocketVersion`    | obs-websocket plugin version |
| `platform`             | `GetVersion.platform`               | `windows`/`macos`/`linux` |
| `platform_description` | `GetVersion.platformDescription`    | full OS string |
| `rpc_version`          | `GetVersion.rpcVersion`             | int — protocol version |
| `studio_mode`          | `GetStudioModeEnabled.studioModeEnabled` | bool |

## `state.stats`

| Field               | Source                          | Notes |
|---------------------|----------------------------------|-------|
| `cpu_usage`         | `GetStats.cpuUsage`             | % |
| `memory_usage`      | `GetStats.memoryUsage`          | MB |
| `available_disk_mb` | `GetStats.availableDiskSpace`   | MB |
| `active_fps`        | `GetStats.activeFps`            | float |
| `render_skipped`    | `GetStats.renderSkippedFrames`  | int |
| `render_total`      | `GetStats.renderTotalFrames`    | int |
| `output_skipped`    | `GetStats.outputSkippedFrames`  | int |
| `output_total`      | `GetStats.outputTotalFrames`    | int |

## `state.scenes`

| Field             | Source                                   | Notes |
|-------------------|-------------------------------------------|-------|
| `current_program` | `GetSceneList.currentProgramSceneName`   | the live output scene |
| `current_preview` | `GetSceneList.currentPreviewSceneName`   | only meaningful in Studio Mode |
| `scenes`          | `GetSceneList.scenes`                    | list of `{sceneIndex, sceneName, sceneUuid}` |
| `current_items`   | `GetSceneItemList.sceneItems`            | sources inside `current_program` |

## `state.inputs`

Raw passthrough of `GetInputList.inputs` — each entry has `inputName`,
`inputKind`, `unversionedInputKind`. `inputKind` is the stable string
identifier used to distinguish source types across platforms:

- `wasapi_input_capture` / `coreaudio_input_capture` / `pulse_input_capture` / `alsa_input_capture` — mic input
- `wasapi_output_capture` / `coreaudio_output_capture` / `pulse_output_capture` — desktop audio
- `dshow_input` / `av_capture_input` / `v4l2_input` — webcam
- `monitor_capture` / `display_capture` — screen capture
- `window_capture` — window capture
- `game_capture` — Windows game hook
- `browser_source` — browser source

## `state.recording`

| Field          | Source                       | Notes |
|----------------|-------------------------------|-------|
| `active`       | `GetRecordStatus.outputActive` | bool |
| `paused`       | `GetRecordStatus.outputPaused` | bool |
| `duration_ms`  | `GetRecordStatus.outputDuration` | int milliseconds |
| `output_path`  | `GetRecordStatus.outputPath`   | path to the file currently being written |
| `bytes`        | `GetRecordStatus.outputBytes`  | bytes written so far |
| `timecode`     | `GetRecordStatus.outputTimecode` | hh:mm:ss.SSS |

## `state.streaming` and `state.virtual_camera`

Same shape as `recording`. Streaming additionally exposes
`reconnecting`, `skipped_frames`, `total_frames`. Virtual camera only has
`active`.

---

## Task patterns → fields

| Task type                                              | Fields |
|--------------------------------------------------------|--------|
| "switch to scene X"                                    | `scenes.current_program` |
| "create a scene named X"                               | `scenes.scenes[].sceneName` |
| "start / stop recording"                               | `recording.active`, `recording.duration_ms` |
| "start streaming"                                      | `streaming.active` |
| "enable Studio Mode"                                   | `app.studio_mode` |
| "add a microphone source"                              | `inputs[].inputKind` ∈ {wasapi/coreaudio/pulse/alsa}_input_capture |
| "enable virtual camera"                                | `virtual_camera.active` |
| "verify scene X has at least one source"               | `scenes.current_items` (after switching to X first) |

---

## What is NOT captured

- **Filter chains on individual sources.** Reachable via `GetSourceFilterList`
  but skipped by default — extend the snapshot if a task targets filters.
- **Audio levels / monitoring state.** Available as events
  (`InputVolumeMeters`) but events are filtered out; querying per-input
  level is expensive.
- **Hotkey bindings, profile name, scene collection name.** Add
  `GetProfileList` / `GetSceneCollectionList` / `GetCurrentProfile` calls
  to the snapshot if needed.
- **Connected NDI / output details.** Off the default surface.

## How to extend

Add another `_safe("name", lambda: c.request("GetWhatever"), {})` row in
`ObsStudioAdapter.snapshot()` and map the response into a new namespace.
The transport's `request()` method is generic over request type.
