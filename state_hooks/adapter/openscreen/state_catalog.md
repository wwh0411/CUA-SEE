# Openscreen State Catalog

Openscreen is an Electron screen-recording app. The Electron main process
opens up to three distinct `BrowserWindow`s (per `electron/windows.ts`)
distinguished by a `windowType=` URL query parameter:

| Window     | URL marker                  | Purpose                       |
|------------|------------------------------|-------------------------------|
| main       | no `windowType` parameter   | launch screen + source picker |
| hud-overlay| `windowType=hud-overlay`    | recording HUD (open while recording) |
| editor     | `windowType=editor`         | post-recording video editor   |

Launch with `--remote-debugging-port=9224` (or whatever port you pick) and
each of those windows shows up as a separate CDP target. The adapter
attaches to one window per snapshot (default: whichever CDP returns first;
pass `window_type=` to force `main`/`hud-overlay`/`editor`) and additionally
lists all live windows via the CDP `/json` HTTP endpoint.

---

## Snapshot shape

```
CanonicalState
├── meta
│   ├── software : "openscreen"
│   ├── window_title : document.title of the attached window
│   ├── filename : null
│   └── modified : null
├── state
│   ├── app       : { window_count, windows[ {id, url, title, type} ] }
│   ├── window    : { type, url, title, visibility_state, has_focus, viewport }
│   ├── editor    : { open, has_export_button, video_count, media{...} }
│   ├── recording : { active }
│   ├── dom       : { ready_state, body_text_len, button_count, input_count, button_labels[], active_element }
│   └── local_storage : { <key>: <value-truncated> }
├── raw  : null
└── extra
    └── probe_errors : [str]
```

## `state.app.windows`

| Field   | Source                                  | Notes |
|---------|------------------------------------------|-------|
| `id`    | CDP `/json[].id`                        | |
| `url`   | CDP `/json[].url`                       | |
| `title` | CDP `/json[].title`                     | |
| `type`  | parsed from URL query `windowType`      | `main` (default), `hud-overlay`, `editor` |

## `state.window`

The attached window's own state. Pass `window_type=` to the adapter
constructor if you need to attach to a specific one.

| Field             | Source                       | Notes |
|-------------------|-------------------------------|-------|
| `type`            | URL query `windowType`       | |
| `url`             | `location.href`              | |
| `title`           | `document.title`             | |
| `visibility_state`| `document.visibilityState`   | |
| `has_focus`       | `document.hasFocus()`        | |
| `viewport`        | `{w, h, dpr}`                | |

## `state.editor`

| Field               | Source                                                    | Notes |
|---------------------|------------------------------------------------------------|-------|
| `open`              | `has_export_button OR window_type=='editor'`              | bool — heuristic |
| `has_export_button` | `document.querySelector('[data-testid="export-button"]')` | exact DOM hook from `video-editor/SettingsPanel.tsx` |
| `video_count`       | `document.querySelectorAll('video').length`               | preview/playback elements |
| `media`             | first `<video>` element properties                        | see below |

### `state.editor.media`

Real `HTMLMediaElement` properties of the first `<video>` — standard DOM API,
so reliable regardless of the app's React internals. `null` when no video.

| Field          | Source              | Notes |
|----------------|---------------------|-------|
| `src`          | `currentSrc`/`src`  | blob: or file URL of the loaded clip |
| `duration`     | `duration`          | seconds; null while metadata loading |
| `current_time` | `currentTime`       | playback head |
| `paused`/`ended`| `paused`/`ended`   | playback state |
| `muted`/`volume`| `muted`/`volume`   | |
| `width`/`height`| `videoWidth`/`videoHeight` | intrinsic resolution |
| `ready_state`  | `readyState`        | 0–4 (HAVE_NOTHING … HAVE_ENOUGH_DATA) |

## `state.dom`

Coarse, selector-agnostic page signals — distinguishes a fully loaded app
window from a blank/loading one, and exposes the visible control labels.

| Field            | Source                                       | Notes |
|------------------|-----------------------------------------------|-------|
| `ready_state`    | `document.readyState`                        | `loading`/`interactive`/`complete` |
| `body_text_len`  | `document.body.innerText.length`             | 0 ⇒ blank window |
| `button_count`   | `querySelectorAll('button').length`          | |
| `input_count`    | `input,select,textarea` count                | |
| `button_labels`  | trimmed text of up to 30 buttons             | e.g. `["Start Recording","Settings"]` — lets a task assert on button presence without app-specific selectors |
| `active_element` | `document.activeElement.tagName`             | focus target |

## `state.local_storage`

Up to 40 `localStorage` entries (values truncated to 500 chars). Electron
React apps commonly persist project lists, last-used source, editor settings,
and recording preferences here — app-agnostic and reliably readable, so it is
often the richest durable state available for this closed app.

## `state.recording`

| Field    | Source                                            | Notes |
|----------|----------------------------------------------------|-------|
| `active` | HUD overlay window present OR `[data-recording=true]` element | heuristic; the renderer's internal `useScreenRecorder` state isn't directly observable |

---

## Task patterns → fields

| Task type                                          | Fields |
|----------------------------------------------------|--------|
| "start recording"                                  | `recording.active` OR `app.windows[].type=='hud-overlay'` |
| "open the editor after recording"                  | `editor.open` OR `app.windows[].type=='editor'` |
| "the main launch window is foreground"             | `window.type=='main'`, `window.has_focus`, `window.visibility_state=='visible'` |
| "Openscreen has N windows open"                    | `app.window_count` |
| "a clip is loaded in the editor"                   | `editor.media.src` set, `editor.media.duration` > 0 |
| "the preview is playing / paused"                  | `editor.media.paused`, `editor.media.current_time` |
| "the <Start/Stop/Export> control is shown"         | `dom.button_labels` contains the label |
| "the app window finished loading"                  | `dom.ready_state=='complete'`, `dom.body_text_len` > 0 |
| "a project / setting was persisted"                | `local_storage[<key>]` present / changed |

---

## What is NOT captured

- **`useScreenRecorder` internal state** (recording duration, chosen
  source, bit-rate). React holds it in a hook; not addressable from the
  page-side DOM without a dedicated probe element in the source. Closest
  proxies: the HUD window is open ⇒ recording is active; `local_storage` may
  persist the chosen source / preferences; `editor.media` gives the recorded
  clip's real duration once it loads in the editor.
- **Output file path of the current recording.** Held by Electron main
  process via `recordingSession` IPC — could be queried by attaching to
  the Node-side debug protocol (not the renderer CDP). Out of scope here.
- **Source picker selection (which screen / window will be recorded).**
  Reachable only after extending the renderer with a probe hook.
- **Audio device list.** Available via the renderer's `MediaDevices` API
  but skipped to keep the snapshot lean.

## How to extend

For richer state, ship a tiny renderer-side change to Openscreen that
mirrors `useScreenRecorder` state into a DOM data-attribute
(`<div data-recording-active={isRecording} data-duration={duration}>...`).
The adapter's `_PROBE_JS` already looks for `[data-recording="true"]`
so any such attribute will be picked up automatically.
