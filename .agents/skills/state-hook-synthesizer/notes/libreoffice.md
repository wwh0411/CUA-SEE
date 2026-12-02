---
name: notes-libreoffice
description: >
  LibreOffice synthesis pipeline knowledge: apt vs snap installation, macro HTTP
  bridge (macOS Hardened Runtime), UNO socket (Linux), frame.activate in Xvfb,
  headless limitations, soffice forwarding. Read by state-hook-synthesizer.
---

# LibreOffice Synthesis Notes

## Connection

The adapter uses different transports per platform due to macOS Hardened Runtime:

| Platform | Transport | Notes |
|----------|-----------|-------|
| **macOS** | Macro HTTP bridge (`urllib`) | LibreOffice Python runtime is code-signed, cannot be exec'd externally |
| **Linux/Ubuntu** | UNO socket (`python3-uno`) | Direct Python-UNO connection, no workaround needed |

Adapter: `state_hooks/libreoffice/adapter.py`

## Installation: Use apt, NOT snap

```bash
# CORRECT:
sudo apt-get install libreoffice

# WRONG:
sudo snap install libreoffice
```

### Why snap breaks the pipeline

snap packages run in a sandbox. The sandbox breaks:
1. **Macro install path**: `_user_scripts_dir()` expects `~/.config/LibreOffice/4/user/Scripts/python/`.
   snap installs to `~/snap/libreoffice/...` — adapter cannot find helper macro.
2. **soffice forwarding**: `soffice "vnd.sun.star.script:..."` forwarding to the
   running instance is blocked by snap sandbox.

### Verify installation

```bash
which soffice
# Expected: /usr/bin/soffice (apt)
# NOT:     /snap/bin/soffice (snap)
```

## macOS: Macro HTTP Bridge Pattern

### Why direct exec fails on macOS

```bash
# FAILS on macOS (exit code -9 = SIGKILL by Hardened Runtime)
/Applications/LibreOffice.app/Contents/Resources/python -c "import uno"
```

macOS Hardened Runtime prevents exec'ing Python from inside a code-signed bundle.

### How the bridge works

```
1. Install helper_macro.py into LibreOffice's user scripts dir
   → ~/Library/Application Support/LibreOffice/4/user/Scripts/python/helper_macro.py

2. helper_macro.py starts a tiny HTTP server on localhost:2017
   (inside LibreOffice's own Python process → no Hardened Runtime issue)

3. adapter.py communicates via HTTP from system Python
   → GET http://localhost:2017/state
   → POST http://localhost:2017/exec  with {"code": "...python..."}

4. Auto-start via xcu event binding (fires on LibreOffice startup):
   registrymodifications.xcu registers:
   vnd.sun.star.script:helper_macro.py$start_server?language=Python&location=user
```

### soffice macro URL format

```bash
# WRONG (Basic macro format):
soffice "macro:///module.module.function"

# CORRECT (Python macro format):
soffice "vnd.sun.star.script:file.py$function?language=Python&location=user"
```

### Hot-reload endpoint

helper_macro.py exposes `/reload` — call this after updating the helper script
to load new code without restarting LibreOffice:
```bash
curl -s http://localhost:2017/reload
```

## Linux: UNO Socket Connection

On Linux (Ubuntu), the adapter connects directly via `python3-uno`:

```python
import subprocess, uno
from com.sun.star.beans import PropertyValue

def connect_uno():
    ctx = uno.getComponentContext()
    smgr = ctx.ServiceManager
    resolver = smgr.createInstanceWithContext(
        "com.sun.star.bridge.UnoUrlResolver", ctx)
    ctx2 = resolver.resolve(
        "uno:socket,host=localhost,port=2002;urp;StarOffice.ComponentContext"
    )
    smgr2 = ctx2.ServiceManager
    desktop = smgr2.createInstanceWithContext("com.sun.star.frame.Desktop", ctx2)
    return desktop
```

Start LibreOffice with UNO socket:
```bash
soffice --headless --accept="socket,host=localhost,port=2002;urp;StarOffice.ComponentContext" &
```

## Helper Macro Paths

```python
def _user_scripts_dir() -> Path:
    if platform.system() == "Darwin":
        return Path.home() / "Library" / "Application Support" \
               / "LibreOffice" / "4" / "user" / "Scripts" / "python"
    else:
        xdg = os.environ.get("XDG_CONFIG_HOME", str(Path.home() / ".config"))
        return Path(xdg) / "LibreOffice" / "4" / "user" / "Scripts" / "python"
```

This function is in `adapter.py` and correctly handles both platforms.
snap installation breaks this because it routes to `~/snap/libreoffice/...`.

## frame.activate() in Different Environments

`_execute_code` calls `frame.activate()` before running pass code to ensure
`getCurrentFrame()` is non-None.

| Environment | Result |
|-------------|--------|
| Normal GUI | Works — frame activates |
| Xvfb (DISPLAY=:99) | Generally works |
| Pure headless (no X server) | FAILS — `getCurrentFrame()` returns None |

### Pure headless fix (not yet implemented)

If pure headless is needed:
```python
# Instead of getCurrentFrame(), enumerate components directly:
components = desktop.getComponents()
enum = components.createEnumeration()
while enum.hasMoreElements():
    comp = enum.nextElement()
    # comp is the first open document
    break
```

This avoids frame activation entirely.

## Recommended Launch (Ubuntu Synthesis)

```bash
# Start Xvfb
DISPLAY=:99 Xvfb :99 -screen 0 1280x1024x24 &

# Start LibreOffice with test file
DISPLAY=:99 LIBREOFFICE_FILE=/path/to/file.docx \
    soffice --accept="socket,host=localhost,port=2002;urp;StarOffice.ComponentContext"
```

## Concurrency: Cleanup Between Tasks

LibreOffice adapter's `_open_source` uses:
```python
_CLOSE_ALL_CODE = """
import uno
from com.sun.star.beans import PropertyValue

ctx = uno.getComponentContext()
smgr = ctx.ServiceManager
desktop = smgr.createInstanceWithContext("com.sun.star.frame.Desktop", ctx)

docs = list(desktop.getComponents())
for doc in docs:
    doc.setModified(False)
    doc.close(True)
"""

# Close with retry (up to 3 times)
for _ in range(3):
    adapter.execute_code(_CLOSE_ALL_CODE)
    # Poll until doc_count == 0 (max 5s)
    for _ in range(10):
        if adapter.snapshot().state.get("doc_props", {}).get("doc_count", 0) == 0:
            break
        time.sleep(0.5)
```

This is called unconditionally before each task (even if no source file) to
ensure no stale documents from previous tasks pollute the state.

## `loadComponentFromURL` Blocking

`loadComponentFromURL` called from HTTP thread (helper macro) can block.

Current workaround: `validate_task.py` doesn't call `open_file()` after
connection (uses `LIBREOFFICE_FILE` env var at launch instead).

For synthesis pipeline Stage 4: if timeout occurs, increase `_TIMEOUT` in
adapter (current default: 30s):
```python
_TIMEOUT = 60  # increase for slow systems
```

## State Catalog Quick Reference

Structure differs by application (Writer, Calc, Impress):

**Writer:**
```
state.doc_props
  .word_count, .char_count, .paragraph_count
  .page_count
  .doc_modified → bool
state.paragraphs[] → list of paragraph dicts
state.tables[]
```

**Calc:**
```
state.doc_props
  .sheet_count
state.sheets[].name, .cells[]
state.active_sheet
state.cursor_cell → {sheet, row, col}
```

**Impress:**
```
state.doc_props
  .slide_count
state.slides[]
state.active_slide_index
```

## Known Issues

- **LO crash on repeated manual inject**: Do NOT manually call curl/adapter
  to retry injection. Each failed inject can leave orphan documents; repeated
  retries can crash LO. Always use `run.py` which handles cleanup via
  `_CLOSE_ALL_CODE`. If LO crashes, the macOS crash dialog blocks the next
  task — kill the dialog with `pkill -f "Problem Reporter"` or restart LO.
  (discovered 2026-06-03)

- **Start Center as component**: LO's Start Center counts as a component in
  `desktop.getComponents()`. It cannot be closed via `doc.close()` and
  interferes with `getCurrentComponent()`. The adapter's `_open_source`
  handles this by using `loadComponentFromURL` which pushes the Start Center
  to background. (discovered 2026-06-03)

- **Page style name varies by system**: `_page_style_info()` looks up
  "Default Page Style" but on some systems it's "Standard" or "Default".
  helper_macro.py now tries all three as fallback. (discovered 2026-06-03)

- **UNO margin rounding**: Margins set to 2500 (1/100mm) may read back as
  2499 due to twip-to-metric conversion. Verifiers should use ±10 tolerance,
  not exact equality. (discovered 2026-06-03)

- **Table borders not in Writer state**: Writer table cells don't expose
  border properties in the state catalog (only Calc cells do). Don't generate
  table border checkpoints for Writer tasks. (discovered 2026-06-03)

- **Footnote anchor is empty**: `fn.getAnchorText().getString()` returns the
  entire paragraph text, not just the anchor word. Use paragraph text search
  to verify footnote placement instead. (discovered 2026-06-03)

- **getCurrentComponent() unreliable**: Use `getComponents()` enumeration
  instead of `getCurrentComponent()` / `getCurrentFrame().getController()`
  in pass code. The latter returns None when LO has no focused window.
  (discovered 2026-06-03)

## What Is NOT Captured

- Real-time spell-check state
- Undo history
- Clipboard content
- Track-changes author attribution
- LibreOffice Extensions state
- Custom toolbar/menu configuration
- File system state (exported PDFs, saved copies)
