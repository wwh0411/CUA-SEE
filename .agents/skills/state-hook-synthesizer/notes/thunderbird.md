---
name: notes-thunderbird
description: >
  Thunderbird synthesis pipeline knowledge: Marionette protocol (NOT BiDi),
  IIFE ExecuteScript ban, active_space 3-level fallback, baseline prefs pattern,
  launch flags. All 8 tasks score 1.00 after fixes. Read by state-hook-synthesizer.
---

# Thunderbird Synthesis Notes

## Connection

- Protocol: **Marionette** (port 2828) — NOT WebDriver BiDi
- Adapter: `state_hooks/thunderbird/adapter.py`
- Profile: requires profile tarball or explicit `THUNDERBIRD_PROFILE_PATH`

### Why Marionette, not BiDi

Thunderbird exposes both WebDriver BiDi (port 9230) and Marionette (port 2828).
**BiDi is useless for this purpose**: `browsingContext.getTree` returns an empty
tree because Thunderbird's main window is chrome-only (a XUL document), not a
browsable web context.

Marionette with `chrome` context gives full access to XPCOM services and all
Thunderbird internals.

## Required Launch Flags

```bash
# macOS:
/Applications/Thunderbird.app/Contents/MacOS/thunderbird \
    --marionette \
    -remote-allow-system-access \
    --profile /path/to/work_profile

# Ubuntu:
thunderbird \
    --marionette \
    -remote-allow-system-access \
    --profile /path/to/work_profile
```

**Both flags are mandatory**:
- `--marionette`: enables the Marionette server on port 2828
- `-remote-allow-system-access`: without this, XPCOM system access raises
  "System access is required" error and most probes fail

## Marionette Frame Protocol

```
Send/receive: "N:json_payload"  where N = JSON byte count
```

Python decoder (exact implementation):
```python
def _recv_msg(self) -> dict:
    while b':' not in self._buf:
        self._buf += self._sock.recv(8192)
    colon = self._buf.index(b':')
    n = int(self._buf[:colon])
    start = colon + 1
    while len(self._buf) < start + n:
        self._buf += self._sock.recv(8192)
    msg = json.loads(self._buf[start:start+n])
    self._buf = self._buf[start+n:]
    return msg
```

## THE MOST CRITICAL BUG: IIFE in ExecuteScript

### The Problem

Marionette's `ExecuteScript` wraps the body in an outer anonymous function:
```javascript
// Marionette runs your body as:
(function(arguments, resolve) { YOUR_BODY_HERE })(...)
```

This means:
```javascript
// BROKEN: IIFE return exits inner function, outer gets undefined
(function() {
  const ret = {};
  ret.volume = 5;
  return ret;   // ← returns to IIFE, not to Marionette
})()

// Marionette receives: undefined
```

### The Fix

**ALWAYS use direct return, NEVER use IIFE:**

```javascript
// CORRECT: direct return in body
const ret = {};
ret.active_space = null;
// ... populate ret ...
return ret;   // ← Marionette receives this
```

**Any Thunderbird pass code or probe that uses IIFE will silently return None.**
This is the most common cause of empty state snapshots in Thunderbird.

## active_space Inference (3-Level Fallback)

Calendar tab opened via `tabmail.openTab('calendar', {})` may not set
`aria-pressed="true"` on the spaces toolbar button, making level 1 detection fail.

```javascript
// Level 1: aria-pressed attribute (most reliable, but may be missing)
const pressedBtn = document.querySelector('.spaces-toolbar-button[aria-pressed="true"]');
if (pressedBtn) return pressedBtn.dataset.spaceId ?? pressedBtn.id.replace('space-', '');

// Level 2: tabmail current tab's spaceButtonId/spaceId
const currentTab = tabmail.currentTabInfo;
if (currentTab?.spaceButtonId) return currentTab.spaceButtonId.replace('spacesButton', '').toLowerCase();
if (currentTab?.mode?.spaceId) return currentTab.mode.spaceId;

// Level 3: modeToSpace lookup (fallback — always works)
const modeToSpace = {
    "mail3PaneTab": "mail",
    "mailMessageTab": "mail",
    "calendar": "calendar",
    "calendarEvent": "calendar",
    "calendarTask": "tasks",
    "tasks": "tasks",
    "chat": "chat",
    "addressBookTab": "addressBook",
    "preferencesTab": null,
    "contentTab": null,
};
const tabMode = tabmail.currentTabInfo?.mode?.name ?? tabmail.currentTabInfo?.mode;
return modeToSpace[tabMode] ?? null;
```

This full 3-level fallback is already in `adapter.py`'s `_PROBE_JS`. Do NOT
simplify it — level 1 and 2 both fail for Calendar in some open patterns.

## Baseline Prefs Pattern

**Critical for diff mode**: If `_open_source()` doesn't set prefs to non-default
values, `PRE == PASS` → diff is empty → verifier agent writes blind (no diff context).

### Default Thunderbird values that are ALREADY the task target

```
mail.uidensity = 1 (default)        → task sets to 0 (compact) or 2 (big)
mail.pane_config.dynamic = 0 (default) → task sets to 2 (wide) or 3 (vertical)
mailnews.default_sort_type = 18 (date) → task sets to 1 (sender)
mailnews.default_sort_order = 2 (desc) → task sets to 1 (asc)
```

### What baseline prefs to set (non-default values)

```javascript
const p = Services.prefs;
// Set to NON-DEFAULT so tasks can set them to their default
p.setIntPref("mail.uidensity", 2);              // tasks set compact(0)/default(1)
p.setIntPref("mail.pane_config.dynamic", 1);    // tasks set wide(2)/vertical(3)
p.setIntPref("mailnews.default_sort_type", 1);  // tasks set date(18)
p.setIntPref("mailnews.default_sort_order", 1); // tasks set desc(2)
p.setIntPref("mailnews.default_view_flags", 0); // tasks set threaded(1)
p.setIntPref("mail.default_send_format", 2);    // tasks set plain(1)
p.setIntPref("mailnews.wraplength", 60);        // tasks set 72/80
p.setBoolPref("mail.thread_without_re", false);
```

This is already in `_open_source()` of `software/thunderbird.py`.

## Pass Code Patterns

### Set UI density

```javascript
const p = Services.prefs;
p.setIntPref("mail.uidensity", 0);  // 0=compact, 1=default, 2=big
// Reload requires restart or notifications
Services.prefs.savePrefFile(null);
return {"ui_density": p.getIntPref("mail.uidensity")};
```

### Set sort order

```javascript
const p = Services.prefs;
p.setIntPref("mailnews.default_sort_type", 18);   // 18=date, 1=sender, etc.
p.setIntPref("mailnews.default_sort_order", 2);   // 2=desc, 1=asc
const ret = {
    sort_type: p.getIntPref("mailnews.default_sort_type"),
    sort_order: p.getIntPref("mailnews.default_sort_order")
};
return ret;
```

### Navigate to Calendar space

```javascript
const tabmail = document.getElementById("tabmail");
tabmail.openTab("calendar", {});
const ret = {};
// Wait a tick then read active space
ret.current_mode = tabmail.currentTabInfo?.mode?.name;
return ret;
```

### Open Preferences tab

```javascript
const tabmail = document.getElementById("tabmail");
window.openOptionsDialog();
// or:
tabmail.openTab("preferencesTab", {});
const ret = {mode: tabmail.currentTabInfo?.mode?.name};
return ret;
```

## State Catalog Quick Reference

```
state.active_space    → "mail" | "calendar" | "tasks" | "chat" | "addressBook" | null
state.tab_mode        → current tab mode name (string)
state.tab_count       → number of open tabs

state.preferences
  .ui_density         → 0 (compact) | 1 (default) | 2 (big)
  .pane_config        → 0 | 1 | 2 (wide) | 3 (vertical)
  .send_format        → 1 (plain) | 2 (html) | 0 (auto)
  .plain_text_wrap_column → int

state.sort_type       → int (18=date, 1=sender, ...)
state.sort_order      → int (1=asc, 2=desc)
state.view_flags      → int (0=flat, 1=threaded)
state.thread_without_re → bool
```

## Profile Management

The synthesis pipeline uses a profile tarball:
- Backup profile: extracted once to `/tmp/tb-synth-<stem>/`
- Work profile: fresh copy per task in `/tmp/tb-synth-work/`
- `prefs.js` is patched to set `mail.offline=true` and `network.offline=true`
  to prevent IMAP reconnection that would clear local mailbox cache

```bash
export THUNDERBIRD_PROFILE_TARBALL=/path/to/thunderbird-profile.tar.gz
# or:
export THUNDERBIRD_PROFILE_PATH=/path/to/existing/profile
```

## Final Scores (All 8 Tasks = 1.00 After Fixes)

| Task | Key diff field | Score |
|------|---------------|-------|
| UI density compact | `preferences.ui_density` 2→0 | 1.00 |
| Sort date descending | `sort_type` 1→18, `sort_order` 1→2 | 1.00 |
| Send format plain text | `preferences.send_format` 2→1 | 1.00 |
| Layout vertical | `preferences.pane_config` 1→3 | 1.00 |
| Enable threaded view | `view_flags` 0→1, `thread_without_re` F→T | 1.00 |
| Plain text wrap 72 | `plain_text_wrap_column` 60→72 | 1.00 |
| Navigate to Calendar | `active_space` mail→calendar, `tab_count` 1→2 | 1.00 |
| Open Preferences tab | `tab_mode` mail3PaneTab→preferencesTab, `tab_count` 1→2 | 1.00 |

## Known Limitations

- Old "blind-mode" evaluators in `state_hooks/thunderbird/evaluators/synthesized/`
  were promoted before the diff-mode improvements. Need `--overwrite` to replace.
- Ubuntu untested (macOS only) — address book names differ (English vs Chinese).
  Verifiers must NOT hardcode address book names.
- Not captured: message content, per-folder sort settings, calendar events,
  filter rules, extension states.

## Key Files

| File | Purpose |
|------|---------|
| `state_hooks/thunderbird/adapter.py` | ThunderbirdAdapter + MarionetteClient + `_PROBE_JS` |
| `state_hooks/thunderbird/state_catalog.md` | All field documentation |
| `state_hooks/synthesis/software/thunderbird.py` | ThunderbirdSynthPipeline |
| `state_hooks/synthesis/prompts.py` | `make_thunderbird_*` functions |
| `state_hooks/synthesis/batch.py` | Must include `"thunderbird"` in elif branch |
