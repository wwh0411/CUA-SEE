# SMPlayer State Catalog

The adapter uses **three complementary layers**:

| Layer | Source | What it covers |
|-------|--------|----------------|
| L1 | mpv IPC socket | playback / audio / video / subtitle / playlist |
| L2 | X11 `_NET_WM_STATE` (xdotool + xprop) | fullscreen / on-top / maximised |
| L3 | `~/.config/smplayer/smplayer.ini` | persistent preferences (skin, vo/ao, language, …) |

**Why L1 alone is insufficient for window state:**  
SMPlayer embeds mpv as a Qt widget; fullscreen is handled by Qt calling
`showFullScreen()` and setting `Qt::WindowStaysOnTopHint` — neither of which
is propagated to mpv over IPC. Reading mpv's `fullscreen` property always
returns `false` in normal embedded mode. The X11 `_NET_WM_STATE_FULLSCREEN`
atom is the ground-truth source.

**Why L3 lags for live-session changes:**  
`smplayer.ini` is written only when the user clicks **Apply** in the
Preferences dialog (or on quit). Volume / mute / fullscreen toggled during
playback will not be reflected until the next save. For live-session
fullscreen, use `window.fullscreen` (Layer 2). For preferences that only
change through the dialog (skin, vo driver, subtitle font, etc.), the INI
value is accurate.

SMPlayer socket path: `{TempLocation}/smplayer-mpv-{smplayer_pid_in_hex}`
(see `mpvprocess.cpp` lines 101–105 in the SMPlayer source).

---

## Snapshot shape

`raw` is always `None` for SMPlayer — mpv has no canonical save blob;
all interesting state lives in named properties.

```
CanonicalState
├── meta
│   ├── software    : "smplayer"
│   ├── app_version : "mpv 0.36.0+git..."    from get_version
│   ├── filename    : "Big_Buck_Bunny.mp4"   mpv property: filename
│   └── modified    : null                   not applicable
├── state
│   ├── playback    : { ... }                L1 mpv IPC
│   ├── audio       : { ... }                L1 mpv IPC
│   ├── video       : { ... }                L1 mpv IPC
│   ├── subtitle    : { ... }                L1 mpv IPC
│   ├── playlist    : { ... }                L1 mpv IPC
│   ├── window      : { ... }                L2 X11 + L1 (border/scale)
│   ├── preferences : { ... }                L3 smplayer.ini
│   ├── tracks      : [...]                  L1 mpv property: track-list
│   └── metadata    : { ... }                L1 mpv property: metadata
└── extra
    ├── socket_path : str                    the discovered mpv socket
    └── ini_path    : str | null             path to smplayer.ini, or null
```

## `state.playback`

| Field            | mpv property      | Type        | Notes |
|------------------|-------------------|-------------|-------|
| `filename`       | `filename`        | str/null    | basename of currently-loaded file |
| `path`           | `path`            | str/null    | absolute path or URL |
| `media_title`    | `media-title`     | str/null    | from container metadata if present |
| `duration`       | `duration`        | float/null  | seconds |
| `time_pos`       | `time-pos`        | float/null  | current playback position |
| `percent_pos`    | `percent-pos`     | float/null  | 0..100 |
| `paused`         | `pause`           | bool/null   | true if paused |
| `core_idle`      | `core-idle`       | bool/null   | true when no file or fully buffered idle |
| `eof_reached`    | `eof-reached`     | bool/null   | true at end of file |
| `speed`          | `speed`           | float/null  | 1.0 = normal |
| `playback_time`  | `playback-time`   | float/null  | slight semantic differences from `time-pos` in seekable streams |
| `stream_pos`     | `stream-pos`      | int/null    | byte position in source |

## `state.audio`

| Field        | mpv property        | Type        | Notes |
|--------------|---------------------|-------------|-------|
| `volume`     | `volume`            | float/null  | mpv volume, 0..100 (or higher with replaygain) |
| `mute`       | `mute`              | bool/null   | |
| `ao_volume`  | `ao-volume`         | float/null  | system mixer volume if mpv driver supports it |
| `delay`      | `audio-delay`       | float/null  | seconds |
| `track_id`   | `aid`               | int/str/null| current audio track id ("no" if disabled) |
| `codec`      | `audio-codec-name`  | str/null    | |

## `state.video`

| Field          | mpv property        | Type        | Notes |
|----------------|---------------------|-------------|-------|
| `track_id`     | `vid`               | int/str/null| "no" disables video |
| `codec`        | `video-codec-name`  | str/null    | |
| `format`       | `video-format`      | str/null    | container format hint |
| `width`        | `width`             | int/null    | |
| `height`       | `height`            | int/null    | |
| `aspect`       | `video-aspect`      | float/null  | |
| `rotate`       | `video-rotate`      | int/null    | rotation in degrees |
| `deinterlace`  | `deinterlace`       | bool/null   | |

## `state.subtitle`

| Field        | mpv property         | Notes |
|--------------|----------------------|-------|
| `track_id`   | `sid`                | "no" disables; integer otherwise |
| `visible`    | `sub-visibility`     | bool |
| `delay`      | `sub-delay`          | seconds |
| `position`   | `sub-pos`            | vertical position 0..100 |
| `file`       | `sub-file`           | path to external subtitle if loaded |

## `state.playlist`

| Field          | mpv property         | Notes |
|----------------|----------------------|-------|
| `entries`      | `playlist`           | list of `{filename, title?, current?, playing?}` |
| `pos`          | `playlist-pos`       | 0-based; -1 when no entry active |
| `pos_one_based`| `playlist-pos-1`     | convenience |
| `count`        | `playlist-count`     | int |

## `state.window`

| Field        | Source | Notes |
|--------------|--------|-------|
| `fullscreen` | X11 `_NET_WM_STATE_FULLSCREEN` | bool/null — null when xdotool/xprop unavailable |
| `on_top`     | X11 `_NET_WM_STATE_ABOVE`      | bool/null — AlwaysOnTop mode |
| `maximized`  | X11 `_NET_WM_STATE_MAXIMIZED_VERT` | bool/null |
| `border`     | mpv `border`          | bool — window decorations (mpv-controlled) |
| `scale`      | mpv `window-scale`    | float |
| `osd_width`  | mpv `osd-width`       | int (pixels) |
| `osd_height` | mpv `osd-height`      | int (pixels) |

> **Note:** `fullscreen` and `on_top` were previously read from mpv IPC
> (`fullscreen`/`ontop` properties) which always return `false` in embedded
> mode. They are now read from X11 atoms and reflect the actual Qt window state.

## `state.preferences`

Parsed from `~/.config/smplayer/smplayer.ini` (Layer 3). Values reflect the
last time the user clicked **Apply** in the Preferences dialog.

| Field               | INI section / key           | Notes |
|---------------------|-----------------------------|-------|
| `player_bin`        | `[General] mplayer_bin`     | path to mpv binary |
| `video_output`      | `[General] driver/vo`       | e.g. `"gpu"` |
| `audio_output`      | `[General] driver/audio_output` | e.g. `"pulse"` |
| `screenshot_format` | `[General] screenshot_format` | `"png"` / `"jpg"` |
| `screenshot_dir`    | `[General] screenshot_folder` | directory path |
| `preferred_alang`   | `[General] alang`           | preferred audio language code |
| `preferred_slang`   | `[General] slang`           | preferred subtitle language code |
| `audio_lang`        | `[General] audio_lang`      | full language name |
| `subtitle_lang`     | `[General] subtitle_lang`   | full language name |
| `global_volume`     | `[General] global_volume`   | bool — share volume across files |
| `volume_pref`       | `[General] volume`          | int 0–200, saved preference |
| `mute_pref`         | `[General] mute`            | bool, saved preference |
| `use_soft_vol`      | `[General] use_soft_vol`    | bool |
| `softvol_max`       | `[General] softvol_max`     | int |
| `use_ass_subtitles` | `[subtitles] use_ass_subtitles` | bool |
| `enca_lang`         | `[subtitles] enca_lang`     | str |
| `gui_name`          | `[gui] gui`                 | e.g. `"DefaultGui"` / `"MiniGui"` |
| `language`          | `[gui] language`            | UI language |
| `fullscreen_pref`   | `[gui] fullscreen`          | bool — may lag; use `window.fullscreen` for live value |
| `start_in_fullscreen` | `[gui] start_in_fullscreen` | bool |
| `stay_on_top`       | `[gui] stay_on_top`         | 0=Never, 1=Always, 2=WhilePlaying |

## `state.tracks` and `state.metadata`

- `tracks`: full mpv `track-list` — each element has `type` ("video"/"audio"/"sub"),
  `id`, `selected`, `lang`, `codec`, `title`, etc. Used when an evaluator needs to
  verify "which subtitle track is selected".
- `metadata`: container metadata as a flat dict, e.g. `{"Title": "...", "Artist": "..."}`.

---

## Task patterns → fields

| Task type                                    | Fields |
|----------------------------------------------|--------|
| "set volume to N"                            | `audio.volume`, optionally `audio.mute` |
| "mute / unmute"                              | `audio.mute` |
| "load file X"                                | `playback.path` / `playback.filename` |
| "seek to T seconds"                          | `playback.time_pos` (±tol) |
| "pause / resume"                             | `playback.paused` |
| "play at 2× speed"                           | `playback.speed` |
| "enter fullscreen"                           | `window.fullscreen` (X11) |
| "toggle on-top / always on top"              | `window.on_top` (X11) |
| "switch audio track to N"                    | `audio.track_id`; cross-check `tracks[].selected` |
| "switch / disable subtitles"                 | `subtitle.track_id`, `subtitle.visible` |
| "load external subtitle file Y"              | `subtitle.file` |
| "play next/previous in playlist"             | `playlist.pos`, `playlist.entries` |
| "build a 3-file playlist in this order"      | `playlist.count`, `playlist.entries[i].filename` |
| "verify movie reached end"                   | `playback.eof_reached` |
| "verify nothing is playing"                  | `playback.core_idle` and/or `playlist.count == 0` |
| "play at half speed and verify rotation"     | `playback.speed`, `video.rotate` |
| "change GUI skin/theme"                      | `preferences.gui_name` |
| "set video output driver to X"              | `preferences.video_output` |
| "set audio output driver to X"              | `preferences.audio_output` |
| "change screenshot format to png/jpg"        | `preferences.screenshot_format` |
| "set preferred subtitle language"            | `preferences.preferred_slang` |
| "enable/disable ASS subtitle rendering"      | `preferences.use_ass_subtitles` |
| "set stay-on-top to always/while-playing"    | `preferences.stay_on_top` (0/1/2) |

---

## Properties NOT yet exposed

- **mpv**: 400+ properties; add to `_*_PROPS` tuples in `adapter.py` as needed
  (chapter list, A-B loop, video filters, hwdec, equaliser, etc.)
- **smplayer.ini**: many more keys under `[General]`, `[gui]`, `[subtitles]`,
  `[advanced]`, `[filter_*]`; add to `_parse_ini()` as needed
- **Qt UI chrome**: menu open state, which dialog is currently visible — these
  require AT-SPI / qdbus and are out of scope for this adapter
- `extra.socket_path` and `extra.ini_path` let evaluators bypass the catalog
  when a one-off property is needed
