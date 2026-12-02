# VLC State Catalog

## Runtime / Transport

VLC is a native desktop media player. It exposes a built-in **Lua HTTP server**
(`--intf=http`) that responds with JSON on two endpoints:

| Endpoint | Content |
|---|---|
| `GET /requests/status.json` | Full player state: playback, audio, video, equalizer, media info, tracks, stats |
| `GET /requests/playlist.json` | Playlist items with id/name/uri/duration |

Authentication: HTTP Basic Auth — empty username + configured `--http-password`.

Launch command:
```bash
/Applications/VLC.app/Contents/MacOS/VLC \
    --intf=http --http-password=vlc \
    --http-host=127.0.0.1 --http-port=8080 \
    [media_file]
```

No additional transport module required — the adapter uses Python's built-in
`urllib.request`.

---

## Snapshot shape

```
CanonicalState.state
├── playback      — state machine, timing, position, rate, fullscreen
├── audio         — volume, delay, active filters
├── video         — aspect ratio, video effects (hue/brightness/contrast/…)
├── subtitle      — subtitle delay
├── equalizer     — preamp, 10 frequency bands, available presets
├── playlist      — items[], random/loop/repeat flags, count
├── media_meta    — title, artist, album, genre, date, url, … (from item metas)
├── tracks        — codec/bitrate/fps info per stream (Audio stream, Video stream, …)
├── navigation    — chapter, title, chapters_count, titles_count
├── stats         — decoded frames, dropped frames, displayed, corrupted, …
└── app           — VLC version, API version, seek jump size
```

---

## playback

| Field | Source (Lua) | Type | Notes |
|---|---|---|---|
| `state` | `vlc.playlist.status()` | str | `"playing"` / `"paused"` / `"stopped"` |
| `time` | `vlc.player.get_time() / 1e6` | float | Seconds from start |
| `position` | `vlc.player.get_position()` | float | 0.0–1.0 |
| `length` | `item:duration()` | int | Duration in seconds; 0 when nothing loaded |
| `rate` | `vlc.player.get_rate()` | float | 1.0 = normal speed |
| `fullscreen` | `vlc.var.get(vout, "fullscreen")` | bool | False when no video output (audio-only) |
| `current_plid` | `vlc.playlist.current()` | int/null | Playlist item ID of current item |

---

## audio

| Field | Source (Lua) | Type | Notes |
|---|---|---|---|
| `volume` | `vlc.volume.get()` | int | 0–256; 256 = 100% (VLC internal scale) |
| `mute` | derived: `volume == 0` | bool | VLC HTTP API has no dedicated mute field; Ctrl+M sets volume to 0 |
| `delay` | `vlc.player.get_audio_delay()` | int | Microseconds; positive = audio ahead |
| `filters` | `vlc.var.get(aout, "audio-filter")` | list[str] | Active audio filter names |

---

## video

| Field | Source (Lua) | Type | Notes |
|---|---|---|---|
| `aspect_ratio` | `vlc.var.get(vout, "aspect-ratio")` | str | `"default"` / `"16:9"` / `"4:3"` / … |
| `effects.hue` | `vlc.config.get("hue")` | float | 0–360 |
| `effects.brightness` | `vlc.config.get("brightness")` | float | 0.0–2.0 |
| `effects.contrast` | `vlc.config.get("contrast")` | float | 0.0–2.0 |
| `effects.saturation` | `vlc.config.get("saturation")` | float | 0.0–3.0 |
| `effects.gamma` | `vlc.config.get("gamma")` | float | 0.01–10.0 |

Note: `video` fields are only meaningful when a video track is loaded.
All effect values come from VLC's global config, not from a per-file override.

---

## subtitle

| Field | Source (Lua) | Type | Notes |
|---|---|---|---|
| `delay` | `vlc.player.get_subtitle_delay()` | int | Microseconds; positive = subs ahead |

---

## equalizer

| Field | Source (Lua) | Type | Notes |
|---|---|---|---|
| `enabled` | derived: `bands != null` | bool | True when equalizer is active |
| `preamp` | `vlc.equalizer.preampget()` | float | dB; 0.0 when equalizer disabled |
| `bands` | `vlc.equalizer.equalizerget()` | dict[str,float] | Keys are band indices ("0"–"9"); values in dB; `{}` when disabled |
| `presets` | `vlc.equalizer.presets()` | list[str] | Available preset names |

Note: When the equalizer is disabled in VLC, `bands` is `null` in the raw API response. The adapter normalises this to `{}` and sets `enabled=False`.

---

## playlist

| Field | Source (Lua) | Type | Notes |
|---|---|---|---|
| `random` | `vlc.playlist.get_random()` | bool | Shuffle mode |
| `loop` | `vlc.playlist.get_loop()` | bool | Loop playlist |
| `repeat` | `vlc.playlist.get_repeat()` | bool | Repeat current item |
| `count` | len(items) | int | Number of items |
| `items[].id` | `item.id` | int | Playlist item ID |
| `items[].name` | `item.name` | str | Display name |
| `items[].uri` | `item.path` | str | File URI or URL |
| `items[].duration` | `item.duration` | int | Seconds |
| `items[].current` | `current_item_id == item.id` | bool | True for currently playing item |

---

## media_meta

Populated from `item:metas()` when an item is loaded; all fields are `None` when nothing is playing.

| Field | Notes |
|---|---|
| `title` | Track/video title |
| `artist` | Artist name |
| `album` | Album name |
| `track_number` | Track number string |
| `genre` | Genre |
| `date` | Year or full date |
| `url` | Source URL / file URI |
| `description` | Description |
| `language` | Language tag |
| `now_playing` | "Now Playing" metadata (streams) |
| `publisher` | Publisher |
| `encoded_by` | Encoder info |

---

## tracks

A list of dicts, one per stream category reported by VLC. Each dict has:

| Field | Notes |
|---|---|
| `category` | Category name, e.g. `"Audio stream 0"`, `"Video stream 0"`, `"Subtitle stream 0"` |
| `Codec` | Codec name (e.g. `"MPEG Audio layer 3"`) |
| `Bitrate` | Bitrate string (e.g. `"128 kb/s"`) |
| `Sample_rate` | Audio sample rate (e.g. `"44100 Hz"`) |
| `Channels` | Channel layout (e.g. `"Stereo"`) |
| `Frame_rate` | Video frame rate (e.g. `"25"`) |
| `Resolution` | Video resolution (e.g. `"1920x1080"`) |
| `Video_format` | Pixel format / codec |

Exact keys depend on the media file. Unknown at catalog time — evaluators
should use `.get()` rather than direct indexing.

---

## navigation

| Field | Source (Lua) | Type | Notes |
|---|---|---|---|
| `chapter` | `vlc.player.get_chapter_index()` | int/null | 0-based; null when no chapters |
| `title` | `vlc.player.get_title_index()` | int/null | 0-based |
| `chapters_count` | `vlc.player.get_chapters_count()` | int/null | |
| `titles_count` | `vlc.player.get_titles_count()` | int/null | |

---

## stats

Keys match VLC's internal stat names (with underscores removed by Lua).
Common fields:

| Field | Notes |
|---|---|
| `decodedaudio` | Decoded audio blocks |
| `decodedvideo` | Decoded video frames |
| `displayedpictures` | Frames shown on screen |
| `lostpictures` | Dropped frames |
| `corruptedpictures` | Corrupted frames |
| `sentbytes` | Bytes sent (for streaming outputs) |
| `readbytes` | Bytes read from source |
| `inputbitrate` | Input bitrate (b/s) |

---

## app

| Field | Source (Lua) | Type | Notes |
|---|---|---|---|
| `version` | `vlc.misc.version()` | str | e.g. `"3.0.20"` |
| `api_version` | hardcoded `4` in Lua | int | HTTP API version |
| `seek_sec` | `vlc.config.get("short-jump-size")` | int | Short jump in seconds (default 10) |

---

## preferences  ← config file (vlcrc / plist)

Read from the vlcrc file VLC actually uses **for this OS** (`_vlcrc_candidates()`
in `adapter.py`, OS-aware): Linux/Ubuntu → `~/.config/vlc/vlcrc`; macOS native
VLC.app → `~/Library/Preferences/org.videolan.vlc/vlcrc` (BOM-prefixed), with
`~/.config/vlc/vlcrc` as fallback; plus the `org.videolan.vlc.plist` for a few
extra keys. See notes/vlc.md "vlcrc lives in DIFFERENT places per OS".

Keys use `"section.key"` notation; bare `"key"` alias also stored when unambiguous.
Values are `int` or `str` (vlcrc booleans are `0`/`1`).

> **`preferences` reports EFFECTIVE values, not just what's written.**
> vlcrc only lists a key once it has been changed from its factory default, and
> the HTTP interface does not expose the config tree — so a setting left at its
> default would otherwise be *absent*, making default-valued checkpoints fail
> spuriously. The adapter merges a curated factory-default table
> (`_VLC_PREF_DEFAULTS` in `adapter.py`) so a key left at its default reads its
> real value, and "off by default" vs "explicitly off" read identically.
> **Do NOT treat `None`/absent as "goal not met"** for any key listed below —
> read the effective value and compare it to the goal.
>
> **Anti-pattern — never verify by "was the key written".** A checkpoint must
> check the effective *value* (`preferences[<key>] == target`), never whether
> the key is present in vlcrc. A setting already at its target value that was
> not explicitly re-written is still correct and must PASS. Checking
> written-ness causes false negatives (correct state marked FAIL) and fake
> discrimination (passes only because the pass code wrote the key).

### Common keys on Ubuntu

| Key (bare) | Section | Type | Default | Meaning |
|---|---|---|---|---|
| `intf` | main | str | `"qt"` | Interface module: `qt` (default Qt) or `skins2` (Skins interface) |
| `skins2-last` | skins2 | str | `""` | Path to last used skin file when using skins2 interface |
| `play-and-exit` | core | int | `0` | Exit VLC at playlist end (1=exit). "Exit at playlist end" |
| `one-instance` | core | int | `1` | Single-instance mode (0=off) |
| `allow-multiple-instances` | core | int | `0` | Multiple VLC windows (1=on) |
| `input-record-path` | core | str | `""` | Recordings save directory (**this is the real key — NOT `record-path`**) |
| `snapshot-path` | core | str | `""` | Snapshot (frame grab) save directory (empty → Pictures) |
| `snapshot-prefix` | core | str | `"vlcsnap-"` | Snapshot filename prefix |
| `snapshot-format` | core | str | `"png"` | Snapshot image format: `png` / `jpg` / `tiff` |
| `snapshot-sequential` | core | int | `0` | Number snapshots sequentially (1) vs timestamp (0) |
| `max-volume` | core | int | `125` | Max volume % (raise to 200/300) |
| `qt-max-volume` | qt | int | `125` | Maximum percentage shown by the main Qt volume control |
| `aout-samplerate` | core | int | `0` | Forced audio output sample rate in Hz (`0` = auto/source rate) |
| `video-wallpaper` | core | int | `0` | Use video as wallpaper (1=on) |
| `qt-bgcone` | qt | int | `1` | Splash screen cone icon (0=off) |
| `qt-minimal-view` | qt | int | `0` | Minimal interface (1=on) |
| `qt-recentplay` | qt | int | `1` | Remember recently played items (0=off) |
| `global-key-play-pause` | hotkeys | str | `""` | Global play/pause hotkey |
| `key-play-pause` | hotkeys | str | `"Space"` | Local play/pause hotkey |
| `video-filter` | core | str | `""` | Active video filter chain (e.g. `"transform"` for rotation, `"croppadd"` for crop) |
| `transform-type` | transform | str | `""` | Transform type: `90` / `180` / `270` / `hflip` / `vflip` / `transpose` / `anti-transpose` |
| `croppadd-croptop` | croppadd | int | `0` | Crop pad top pixels (Video Effects > Crop tab) |
| `croppadd-cropbottom` | croppadd | int | `0` | Crop pad bottom pixels |
| `croppadd-cropleft` | croppadd | int | `0` | Crop pad left pixels |
| `croppadd-cropright` | croppadd | int | `0` | Crop pad right pixels |
| `sub-autodetect-file` | core | int | `1` | Auto-detect subtitle files (0=off disables subtitle auto-loading) |

### Access pattern

```python
prefs = state.get("preferences", {})

# section-prefixed first, bare key as fallback. The 3rd arg is the factory
# default — usually redundant now that the adapter merges defaults into
# `preferences`, but harmless and explicit.
def pref(key, section_key, default=None):
    return prefs.get(section_key, prefs.get(key, default))

cone    = pref("qt-bgcone",         "qt.qt-bgcone",         1)   # 0 = disabled
max_vol = pref("max-volume",        "max-volume",           125)
qt_max  = pref("qt-max-volume",     "qt.qt-max-volume",     125)
rec     = pref("input-record-path", "core.input-record-path", "")
exit_at = pref("play-and-exit",     "core.play-and-exit",   0)   # 0 = stay open
snap_fmt= pref("snapshot-format",   "core.snapshot-format", "png")
minimal = pref("qt-minimal-view",   "qt.qt-minimal-view",   0)

# Compare the effective value to the goal — e.g. "Exit at playlist end off":
#   Reason(int(exit_at) == 0, ...)
```

### macOS note
On macOS `.app`, `vlcrc` may not exist — `preferences` would then contain only
plist keys (window positions, Sparkle settings). Because the adapter merges
factory defaults, the keys in the table above still resolve to their default
values, so checkpoints can compare directly without a `None`-skip hack:

```python
cone = prefs.get("qt.qt-bgcone", prefs.get("qt-bgcone", 1))  # default merged
return Reason(cone == 0, f"qt-bgcone={cone} (0=disabled)")
```

Only fall back to a `None`-skip for keys **not** in the default table (truly
unknown coverage).

---

## Common task patterns

| Task category | Fields to check |
|---|---|
| Play / pause / stop | `playback.state` |
| Seek / jump to time | `playback.time`, `playback.position` |
| Change volume | `audio.volume` |
| Toggle fullscreen | `playback.fullscreen` |
| Toggle shuffle | `playlist.random` |
| Toggle loop | `playlist.loop` |
| Change playback speed | `playback.rate` |
| Add subtitle delay | `subtitle.delay` |
| Add audio delay | `audio.delay` |
| Enable equalizer / set band | `equalizer.preamp`, `equalizer.bands` |
| Change aspect ratio | `video.aspect_ratio` |
| Adjust video effects | `video.effects.*` |
| Add file to playlist | `playlist.count`, `playlist.items` |
| Navigate chapters | `navigation.chapter`, `navigation.chapters_count` |
| Check current media title | `media_meta.title` |
| Check codec info | `tracks[].Codec`, `tracks[].Bitrate` |
| Disable splash screen cone | `preferences["qt-bgcone"]` == 0 |
| Enable minimal interface | `preferences["qt-minimal-view"]` == 1 |
| Set core maximum volume to 200% | `preferences["max-volume"]` >= 200 |
| Set the main Qt volume control maximum to 200% | `preferences["qt-max-volume"]` == 200 |
| Change recordings folder | `"Desktop"` in `preferences["input-record-path"]` |
| Turn off Exit-at-playlist-end | `preferences["play-and-exit"]` == 0 |
| Set snapshot folder | `"Desktop"` in `preferences["snapshot-path"]` |
| Set snapshot format | `preferences["snapshot-format"]` == `"png"` |
| Set snapshot prefix | `preferences["snapshot-prefix"]` == `"..."` |
| Set audio output sample rate | `preferences["aout-samplerate"]` == 44100 |
| Allow multiple instances | `preferences["allow-multiple-instances"]` == 1 |
| Enable global hotkeys | `preferences["global-key-play-pause"]` non-empty |
| Enable video wallpaper | `preferences["video-wallpaper"]` == 1 |

---

## Filesystem namespace (auto-injected by pipeline)

The synthesis pipeline automatically probes file paths mentioned in the task
instruction and injects a `filesystem` namespace into the state dict. This is
NOT part of the VLC adapter itself — it is added by `_generic_live.py` after
each snapshot.

| Field | Type | Description |
|-------|------|-------------|
| `filesystem.files[]` | list | One entry per path extracted from instruction |
| `filesystem.files[].path` | str | Original canonical path (e.g. `/home/user/Desktop/out.mp3`) |
| `filesystem.files[].exists` | bool | Whether the file exists on disk |
| `filesystem.files[].size` | int | File size in bytes (0 if missing) |
| `filesystem.files[].non_empty` | bool | `size > 0` |

**Verifier example** for file-creation tasks (convert, export, save-as):

```python
def cp_output_file_exists(state: dict) -> Reason:
    for f in state.get("filesystem", {}).get("files", []):
        if "output.mp3" in f["path"]:
            if f["exists"] and f["non_empty"]:
                return Reason(True, f"output file exists ({f['size']} bytes)")
            return Reason(False, f"output file missing or empty at {f['path']}")
    return Reason(False, "output path not found in filesystem probe")
```

This namespace is available for **all software**, not just VLC.

---

## What is NOT captured

- **Individual audio/subtitle/video track selection** — which specific track ID is active. VLC's HTTP API (`getstatus()` in httprequests.lua) does not expose `audiotrack`, `videotrack`, or `subtitletrack` (i.e. `audio-es`, `video-es`, `spu-es`) as status fields. Only stream codec info is available via `information.category`.
- **True mute flag** — no dedicated mute field; `audio.mute` is derived as `volume == 0`. Programmatic mute via the HTTP API (`command=volume&val=0`) and keyboard Ctrl+M both result in volume=0; there is no separate boolean for mute state.
- **Deinterlace mode** — not exposed via HTTP JSON.
- **Renderer / Chromecast target** — `/requests/rd.json` exists but not included in snapshot (low-value for tasks).
- **VLM broadcast state** — very specialized, excluded.
- **Zoom level** — no HTTP endpoint for runtime zoom. (Crop geometry is now partially captured via vlcrc `croppadd-*` preferences when set through Video Effects > Crop tab.)
- **Screenshot path** — config-only, not in HTTP state.
- **Open/close dialog state** — no access to native UI state.

---

## How to extend

To add new status fields: find them in
`/share/lua/intf/modules/httprequests.lua` `getstatus()` and map them in
`adapter.py`'s `snapshot()`.

To add playlist-item fields: see `parseplaylist()` in the same file.

To add navigation/chapter detail: `vlc.player.get_chapter_index()` etc. are
already called; richer struct can be fetched by adapting the Telnet/CLI
interface (not currently used).
