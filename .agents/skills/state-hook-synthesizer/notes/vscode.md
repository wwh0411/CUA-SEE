---
name: notes-vscode
description: >
  VSCode synthesis pipeline knowledge: 6 critical bugs and fixes, pass code
  execution model (Python subprocess not CDP), path virtualization, known score
  improvements. Read by state-hook-synthesizer for VSCode tasks.
---

# VSCode Synthesis Notes

## Connection

- Protocol: CDP (via `state_hooks/core/transports/cdp.py`)
- Port: **9222** (VSCodium also 9222)
- Adapter: `state_hooks/vscode/adapter.py`
- Software pipeline: `state_hooks/synthesis/software/vscode.py`

## CRITICAL: Pass Code Must Be Python, NOT CDP JavaScript

### Why `require('vscode')` Fails

VSCode's Electron renderer uses webpack bundling. `require` is NOT available
as a global in the CDP evaluation context. `window.require('vscode')` is the
Extension Host API, which is isolated in a separate process — not accessible
from the CDP renderer.

```javascript
// DOES NOT WORK — always returns undefined/error
require('vscode').window.showInformationMessage("test")
window.require('vscode').commands.executeCommand('workbench.action.openSettings')
```

**Fix**: VSCode pass code MUST be Python subprocess, not CDP JavaScript.

### Correct VSCode Pass Code Pattern

```python
import subprocess
import shutil
import os

def _code_bin() -> str:
    """Find the VS Code CLI binary."""
    # macOS: not in PATH by default, need explicit path
    if os.path.exists("/Applications/Visual Studio Code.app"):
        return ("/Applications/Visual Studio Code.app"
                "/Contents/Resources/app/bin/code")
    # Linux: usually in PATH
    return shutil.which("code") or "code"

def execute_pass(local_path: str):
    """Modify file and open in VS Code."""
    # 1. Modify the file content
    with open(local_path, "w") as f:
        f.write("# modified content\n")

    # 2. Open in running VS Code instance
    subprocess.run([_code_bin(), "--reuse-window", local_path], check=False)

    # 3. Wait for file system watcher
    import time
    time.sleep(1.5)
```

## Path Virtualization (macOS ↔ Ubuntu)

### The Problem

Task instructions use Linux paths: `/home/user/projects/cli.py`.
macOS `/home` is a symlink to `/Users` on some systems, but `/home/user/` does
NOT exist and is not writable.

### The Solution (already in `software/vscode.py`)

```python
# macOS: /home/user/ → /path/to/project
# Ubuntu: no remapping needed

VSCODE_SYNTH_HOME = os.environ.get(
    "VSCODE_SYNTH_HOME",
    "/path/to/project"  # macOS default
)

def _to_local_path(canonical: str) -> str:
    """Map /home/user/... to local writable path on macOS."""
    if platform.system() != "Darwin":
        return canonical
    return canonical.replace("/home/user/", f"{VSCODE_SYNTH_HOME}/user/")
```

**Before synthesis on macOS**:
```bash
mkdir -p /path/to/project
# Or set custom:
export VSCODE_SYNTH_HOME=/your/path
```

**For verifiers — always use `endswith()` not absolute path**:
```python
def cp_active_file(state: dict) -> Reason:
    active = state.get("editors", {}).get("active_file", "")
    if not active.endswith("cli.py"):  # NOT == "/home/user/projects/cli.py"
        return Reason(False, f"expected file ending with 'cli.py', got {active!r}")
    return Reason(True, "ok")
```

The PATH NOTE is injected into prompts: "Use `endswith` or `os.path.basename`
to check file paths — absolute paths differ between macOS and Ubuntu."

## The 6 Critical Bugs (All Fixed)

### Bug 1: `require is not defined`
- **File**: `state_hooks/synthesis/software/vscode.py`
- **Symptom**: All pass code fails immediately, PRE == PASS, no diff
- **Fix**: Changed `pass_code_lang` to `"python"`, `_execute_pass` uses subprocess
- **Status**: FIXED — do NOT reintroduce CDP JS for VSCode pass code

### Bug 2: `code: No such file or directory`
- **File**: `state_hooks/synthesis/software/vscode.py`
- **Symptom**: subprocess call fails, file not opened in VS Code
- **Fix**: Added `_code_bin()` with hardcoded macOS path (see above)
- **Status**: FIXED

### Bug 3: `'bool' object is not subscriptable` in diff.py
- **File**: `state_hooks/synthesis/diff.py`
- **Symptom**: Diff calculation crashes when state has boolean values
- **Fix**: `str(c.get("value") or "")[:50]` instead of `(c.get("value") or "")[:50]`
- **Status**: FIXED — affects ALL non-drawio software (drawio cells always have string values)
- **Watch for**: If you see this error after a code change to `diff.py`, re-apply the fix

### Bug 4: `_open_source` used `require`
- **File**: `state_hooks/synthesis/software/vscode.py`
- **Symptom**: Source file not opened before pass code runs
- **Fix**: Changed to `subprocess.run([_code_bin(), "--reuse-window", path])`
- **Status**: FIXED

### Bug 5: Linux paths not writable on macOS
- **File**: `state_hooks/synthesis/software/vscode.py`
- **Symptom**: Pass code writes to `/home/user/...` which doesn't exist on macOS
- **Fix**: Path virtualization via `_to_local_path()` (see above)
- **Status**: FIXED — set `VSCODE_SYNTH_HOME` before running

### Bug 6: `_run_checkpoint` passed outer CanonicalState dict
- **File**: `state_hooks/synthesis/validators.py`
- **Symptom**: isolation shows `active_file=''` but PASS.json clearly has value;
  all isolation checks return False; `pass_cp_score` = 0
- **Root cause**: `state.to_dict()` returns outer dict `{schema_version, software, state: {...}}`.
  Checkpoints access `state["editors"]` which doesn't exist at outer level.
- **Fix**: Pass `state.state` (inner dict) not `state.to_dict()`
- **Status**: FIXED — if you see this pattern recurring, check `validators.py`
- **Diagnostic**: `active_file=''` in isolation despite non-empty PASS.json = this bug

```python
# validators.py — CORRECT version:
if hasattr(state, "state") and isinstance(getattr(state, "state"), dict):
    state_arg = state.state   # ← inner dict
elif isinstance(state, dict) and "state" in state and "software" in state:
    state_arg = state.get("state") or state  # ← unwrap outer
else:
    state_arg = state
```

## VSCode Pass Code Execution Model

```
1. _open_source(): copies source file to local path, opens in VS Code
2. LLM-generated pass code: Python subprocess that modifies files
   - Reads file content
   - Applies text modification
   - Writes back
3. code --reuse-window <path>: focuses the file in running VS Code
4. sleep(1.5): wait for file watcher to detect change
5. adapter.snapshot(): captures state via CDP (DOM scraping + some IPC)
```

**What CDP CAN access in VS Code**:
- DOM-based state: status bar items, open tabs, activity bar
- `window.*` globals VS Code exposes
- File system via Node's `require('fs')` (if enabled)

**What CDP CANNOT access**:
- Extension Host APIs (git branch via git extension, language server)
- Other renderer processes
- Private `_serviceBrand` APIs

## State Catalog Quick Reference

```
state.editors
  .active_file     → absolute path (platform-specific — use endswith())
  .open_files[]    → list of open editor paths
  .modified_files[] → files with unsaved changes

state.ui
  .activity_bar    → active activity (explorer/search/git/extensions)
  .sidebar_visible → True/False
  .status_bar[]    → list of {label, text} items (from DOM)

state.git            (if git extension active — may be empty)
  .branch
  .changes_count
```

## Score Results (After All 6 Bug Fixes)

| Task | Before | After | Notes |
|------|--------|-------|-------|
| cli-e5b731 | 0.00 | 1.00 | Clean pass |
| compatibilit-67a08c | 0.00 | 1.00 | Clean pass |
| compatibilit-cbf5c7 | 0.00 | 0.75 | |
| cli-fff7e6 | 0.00 | 0.67 | |
| doctor-49eb9c | 0.00 | 0.33 | UI-only ops (Source Control sidebar, Find&Replace widget) |

`doctor-49eb9c` at 0.33 is a known limit: tasks requiring Source Control
sidebar UI interactions cannot be automated via Python subprocess. This is NOT
a bug — document it as a platform limit.

## Platform Differences

| | macOS | Ubuntu (OS-Gym target) |
|---|---|---|
| `code` binary | Not in PATH, explicit path needed | In PATH via `which code` |
| File paths | `/path/to/project` | `/home/user/...` |
| Path remapping | `_to_local_path()` needed | Not needed |

## What Is NOT Captured

- Extension state (git commit history, installed extensions list)
- Debug session state
- Terminal content
- Language server diagnostics (not accessible via CDP renderer)
- Workspace trust state
