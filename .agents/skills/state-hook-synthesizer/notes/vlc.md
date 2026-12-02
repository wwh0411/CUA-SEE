---
name: notes-vlc
description: >
  VLC synthesis pipeline knowledge: HTTP API patterns, vlcrc preferences,
  known bugs (pl_items index crash, wrong instruction file), valid verifiers,
  platform differences. Read by state-hook-synthesizer for VLC tasks.
---

# VLC Synthesis Notes

## Connection

- Protocol: VLC built-in Lua HTTP server (REST API)
- Default port: **8080**
- Auth: default password is empty or "vlc"
- Adapter: `state_hooks/vlc/adapter.py`
- Transport: `urllib.request` (no new transport needed — adapter uses HTTP directly)

## Starting VLC for Synthesis

```bash
# macOS
/Applications/VLC.app/Contents/MacOS/VLC \
    --http-host localhost --http-port 8080 --http-password "" \
    <optional_media_file>

# Ubuntu
vlc --http-host localhost --http-port 8080 --http-password "" \
    <optional_media_file>
```

## Pass Code: mpv IPC Commands via HTTP API

VLC's HTTP API accepts commands via query parameters:

```python
import urllib.request

BASE = "http://localhost:8080/requests/status.json"
AUTH = None  # or HTTPPasswordMgr if password set

def vlc_cmd(command: str, **kwargs):
    params = f"command={command}"
    for k, v in kwargs.items():
        params += f"&{k}={v}"
    url = f"{BASE}?{params}"
    with urllib.request.urlopen(url) as resp:
        return resp.read()

# Examples:
vlc_cmd("pl_play")                           # play
vlc_cmd("pl_pause")                          # pause
vlc_cmd("volume", val=256)                   # set volume (0-512, 256=100%)
vlc_cmd("pl_loop")                           # toggle loop
vlc_cmd("pl_repeat")                         # toggle repeat
vlc_cmd("pl_random")                         # toggle shuffle
vlc_cmd("in_play", input="file:///path/to/media")  # load and play file
vlc_cmd("pl_stop")                           # stop
vlc_cmd("pl_empty")                          # empty playlist
vlc_cmd("seek", val=120)                     # seek to 120 seconds
vlc_cmd("fullscreen")                        # toggle fullscreen
```

Volume mapping: VLC HTTP API uses 0-512 where 256 = 100%.
State catalog stores normalized 0-200 range. Check catalog for exact mapping.

## State Catalog Quick Reference

```
state.playback
  .state          → "playing" | "paused" | "stopped"
  .filename       → current file name
  .time_pos       → position in seconds
  .loop_enabled   → True/False (loop mode)
  .repeat_enabled → True/False (single repeat)
  .random_enabled → True/False (shuffle)
  .volume         → 0-200 (VLC normalizes 0-512 → 0-200)

state.preferences    ← read from vlcrc config file (NOT HTTP API)
  "qt.qt-bgcone"     → "0" or "1" (splash cone: 0=disabled)
  "qt.qt-privacy-ask" → "0" or "1"
  "hotkeys.key-play-pause" → keyname string
  "hotkeys.global-key-play-pause"
  "core.loop"        → "0" or "1"
  "core.repeat"      → "0" or "1"
  "core.volume"      → "256" (string)
  NOTE: these are RAW STRINGS from INI file — cast as needed
```

## Critical Bug 1: pl_items Index Error (FIXED)

**Symptom**: `list index out of range` in `adapter.snapshot()`

**Root cause**: Original code did `pl_items[playback["current_plid"] - 1]`, treating
VLC's playlist IDs as 0-based array indices. VLC IDs are NOT contiguous:
- The first added item might have `id="13"`, not `id="1"`
- `current_plid = -1` when VLC is idle → `pl_items[-2]` → IndexError

**Fix** (already in adapter.py — do NOT reintroduce the old pattern):
```python
# WRONG — never do this:
current_item = pl_items[playback["current_plid"] - 1]

# CORRECT:
plid = playback.get("current_plid", -1)
current_item = next(
    (it for it in pl_items if str(it.get("id", "")) == str(plid) and plid > 0),
    None
)
```

**General rule**: ANY time a software returns opaque IDs (GIMP layer IDs, VLC
playlist IDs, drawio cell IDs), NEVER use them as array indices. Always look up
by ID equality.

## Critical Bug 2: Preferences Not Available via HTTP API

**Symptom**: VLC preferences (splash cone, max volume, hotkeys) always show as
default values in state. HTTP API returns None for these fields.

**Root cause**: VLC HTTP API only exposes playback control state. It does NOT
expose Qt preferences or hotkey settings.

**Fix** (already in adapter.py): `_read_vlcrc()` reads preferences directly:
```python
# Linux/Ubuntu:
~/.config/vlc/vlcrc   (INI format with sections)

# macOS:
~/Library/Preferences/org.videolan.vlc.plist  (plist binary)
```

Parsed into `state.preferences` as `"section.key"` flat dict.
Example: `state["preferences"]["qt.qt-bgcone"]` = `"0"` (string).

**For verifiers checking preferences**: always cast to int/bool:
```python
def cp_splash_cone_disabled(state: dict) -> Reason:
    val = state.get("preferences", {}).get("qt.qt-bgcone")
    if val is None:
        return Reason(False, "qt.qt-bgcone not in preferences (vlcrc not found?)")
    if int(val) != 0:
        return Reason(False, f"expected qt-bgcone=0, got {val!r}")
    return Reason(True, "ok")
```

## vlcrc Format Reference

```ini
[qt]
qt-privacy-ask=0
qt-bgcone=1       # 0=disabled, 1=enabled (default)

[hotkeys]
key-play-pause=Space
global-key-play-pause=media-play-pause

[core]
loop=0
repeat=0
volume=256
```

vlcrc path:
- Linux: `~/.config/vlc/vlcrc`
- macOS: `~/Library/Preferences/org.videolan.vlc.plist`
- Ubuntu VM (OS-Gym): `~/.config/vlc/vlcrc`

## Instructions File

**IMPORTANT**: Use the VLC-specific instructions file, NOT the VSCode one.

```
task_synthesis/output/vlc_instructions.json   ← correct (17 VLC tasks)
task_synthesis/output/vscode/runs/1/instructions.json  ← WRONG (programming tasks)
```

The wrong file produces tasks like "add a variable to Python file" that VLC
cannot execute.

## Known Bad Verifiers (from previous synthesis runs)

These verifiers were generated from wrong instruction files or have known issues:
- `vlc_synth_cli_*.py`, `vlc_synth_compatibilit_*.py`, `vlc_synth_doctor_*.py`
  → generated from VSCode instructions, should be deleted
- `vlc_synth_could_you_play_c8b335.py` → revision drift, checkpoints weakened to
  "VLC is running = task done"
- `vlc_synth_play_the_latest_a6f3bc.py` → task requires Google Play streaming,
  impossible to synthesize

## Platform Differences

| Feature | macOS | Ubuntu (OS-Gym) |
|---------|-------|-----------------|
| vlcrc path | plist | `~/.config/vlc/vlcrc` |
| hotkeys in preferences | plist key-value | vlcrc `[hotkeys]` section |
| Synthesis target | macOS (dev) | Ubuntu (evaluation) |

Verifiers checking hotkeys work on Ubuntu (vlcrc) but may show `val=None` on
macOS if plist parsing doesn't handle all key types. Mark these as platform-
conditional in verifier notes.

## State-Searcher for Diagnosis

VLC state is flat key-value (no label-indexed cells). Pass `state_searcher=None`
in `diagnose_pass_failures()`. Value-mismatch diagnoses don't need cell search.

## What Is NOT Captured

- Qt preferences not in vlcrc (e.g., equalizer settings)
- Audio equalizer band values (not exposed via HTTP API)
- Subtitle rendering options
- Individual playlist item metadata (only playback state)
- Network stream buffer fill level
