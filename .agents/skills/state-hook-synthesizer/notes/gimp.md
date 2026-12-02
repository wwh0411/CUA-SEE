---
name: notes-gimp
description: >
  GIMP 3.x synthesis pipeline knowledge: complete 2.x→3.x API rename table,
  Script-Fu server startup requirement, vector return format, 7 bug fixes,
  path virtualization. Read by state-hook-synthesizer for GIMP tasks.
---

# GIMP Synthesis Notes

## Connection

- Protocol: Script-Fu TCP server (binary frame protocol)
- Default port: **10008**
- Adapter: `state_hooks/gimp/adapter.py`
- Transport: raw socket with binary frame encoding (not JSON, not text lines)

## Binary Frame Protocol

```python
# Command frame:  b'G' + struct.pack('>H', len(cmd)) + cmd.encode()
# Response frame: 4-byte header: b'G' + 1-byte status + 2-byte big-endian length
#                 then body bytes

import struct, socket

def send_script_fu(sock, code: str) -> str:
    cmd = code.encode('utf-8')
    sock.sendall(b'G' + struct.pack('>H', len(cmd)) + cmd)
    # Read 4-byte header
    header = b''
    while len(header) < 4:
        header += sock.recv(4 - len(header))
    magic, status, body_len = header[0:1], header[1], struct.unpack('>H', header[2:4])[0]
    body = b''
    while len(body) < body_len:
        body += sock.recv(body_len - len(body))
    return body.decode('utf-8', errors='replace')
```

**NEVER** use `readline()` or assume newline-delimited text. The protocol is binary.

## CRITICAL: Server Must Be Started Manually on macOS (GIMP 3.x)

### Why auto-start fails

- GIMP 2.x: `gimp --batch '(server-start port)'` worked
- GIMP 3.x: `(server-start)` was removed from PDB. `script-fu-server` binary
  exists but MUST be called from within GIMP's process, not externally

### Manual startup procedure (macOS, GIMP 3.x)

1. Open GIMP GUI
2. Menu: Filters → Script-Fu → Start Server...
3. Set port to 10008, click Start
4. GIMP UI will freeze (cursor spins) — **this is NORMAL**
5. The TCP port is now accepting connections

### Checking if server is running

```bash
nc -z localhost 10008 && echo "Script-Fu server ready" || echo "Not ready"
```

### Ubuntu (GIMP 2.x)

On Ubuntu, GIMP 2.x auto-start is available:
```bash
gimp --no-interface --batch '(let* ((server (car (gimp-display-new 0)))) (server-start 10008 0) 0)' &
```

This difference is critical — macOS dev runs 3.x manually; Ubuntu prod runs 2.x auto.

## GIMP 3.x API Changes — Complete Rename Table

LLMs are trained primarily on GIMP 2.x documentation. Pass code and verifiers
**will** use 2.x API names unless you explicitly override them. Use this table.

| GIMP 2.x (wrong on 3.x) | GIMP 3.x (correct) | Notes |
|--------------------------|---------------------|-------|
| `(gimp-image-list)` | `(gimp-get-images)` | Returns `(#(id1 id2 ...))` — see vector section |
| `(gimp-image-width img)` | `(gimp-image-get-width img)` | |
| `(gimp-image-height img)` | `(gimp-image-get-height img)` | |
| `(gimp-image-base-type img)` | `(gimp-image-get-base-type img)` | |
| `(gimp-image-get-filename img)` | `(gimp-image-get-file img)` | Returns path string |
| `(gimp-image-resolution img)` | `(gimp-image-get-resolution img)` | |
| `(gimp-image-get-active-layer img)` | `(vector-ref (car (gimp-image-get-selected-layers img)) 0)` | Returns vector |
| `(gimp-image-get-active-drawable img)` | `(vector-ref (car (gimp-image-get-selected-drawables img)) 0)` | |
| `(gimp-image-set-active-layer img l)` | `(gimp-image-set-selected-layers img (vector l))` | Input is also vector |
| `(gimp-image-select-contiguous-color img op x y)` | `(gimp-image-select-contiguous-color img op drawable x y)` | Extra `drawable` arg |
| `(file-png-save NONINT img d path nm 0 9 1 1 1 1 1)` | `(file-png-export NONINT img path 0 9 1 1 1 1 1)` | Different arg count |
| `(file-jpeg-save ...)` | `(file-jpeg-export ...)` | |
| `(plug-in-gauss-blur NONINT img d R R 0)` | `(gimp-drawable-merge-new-filter d "gegl:gaussian-blur" 0 LAYER-MODE-REPLACE 1.0 "std-dev-x" R "std-dev-y" R)` | Completely different |
| `(plug-in-bucket-fill ...)` | `(gimp-drawable-edit-bucket-fill d mode x y)` | |
| `NORMAL-MODE`, `MULTIPLY-MODE` | `LAYER-MODE-NORMAL`, `LAYER-MODE-MULTIPLY` | All mode constants |
| `(gimp-context-set-foreground '(R G B))` | `(gimp-context-set-foreground "#rrggbb")` | Hex string OR list works |

### GIMP 3.x procedures that still work (2.x compatible)

- `gimp-file-load`, `gimp-display-new`
- `gimp-image-flatten`, `gimp-image-convert-grayscale`
- `gimp-image-select-rectangle`, `gimp-image-delete`, `gimp-display-delete`
- `gimp-image-clean-all`, `gimp-selection-none`
- `gimp-context-set-foreground` / `gimp-context-get-foreground`
- `gimp-drawable-hue-saturation`, `gimp-drawable-brightness-contrast`

### GIMP 3.x procedures that DO NOT EXIST

- `gimp-selection-to-path` — no replacement available
- `gimp-display-list` — not accessible from Script-Fu

## CRITICAL: Vector Return Format in GIMP 3.x

`(gimp-get-images)` returns a LIST containing ONE VECTOR:
```scheme
;; Return value structure:
;; (#(id1 id2 id3))
;; = a list of 1 element, where that element is a vector of image IDs

;; WRONG ways to extract:
(car (gimp-get-images))           ; returns the vector, not an ID
(cadr (gimp-get-images))          ; cadr of single-element list = ERROR
(car (gimp-get-images 1))         ; GIMP doesn't take 1 as arg

;; CORRECT way:
(vector-ref (car (gimp-get-images)) 0)  ; get first element of the vector
```

Adapter's `_parse_id_list()` handles both GIMP 2.x list format and 3.x vector
format. Do NOT bypass the adapter's parse functions.

## Path Virtualization

Task instructions use `/home/user/Pictures/image.png`.
macOS doesn't have `/home/user/Pictures/`.

**Fix in `software/gimp.py`**: `_open_source` pre-loads a real file from
`crawled_files/png/` and injects its ID into the pass prompt.

Pass code prompt says: "Image is already loaded with id `<N>`. Do NOT call
`gimp-file-load` — use the already-loaded image."

For verifiers: check basename, not absolute path:
```python
def cp_export_path(state: dict) -> Reason:
    # Don't check absolute path — differs across platforms
    # Check that SOME file was exported (file exists in output dir)
    ...
```

## Image Cleanup Between Tasks

GIMP 3.x does not expose `display-list` to Script-Fu, so cleanup requires:

```scheme
;; Close all open images (adapter's _close_all_gimp_images):
(let* ((imgs (car (gimp-get-images))))
  (let loop ((i 0))
    (when (< i (vector-length imgs))
      (let ((img (vector-ref imgs i)))
        (gimp-image-delete img))
      (loop (+ i 1)))))
```

Display cleanup: probe display IDs 1-50, delete each silently:
```scheme
(let loop ((id 1))
  (when (<= id 50)
    (gimp-display-delete id)  ; ignore errors
    (loop (+ id 1))))
```

## Bug 7 (Global): Revision Drift — Fake 1.00 Scores

**Symptom**: Score jumps from 0.14 to 1.00 after revision, but PASS code fails.
Verifier has `Reason(True, "inferred from task completion")`.

**Root cause**: When PASS code fails to execute, PASS state is empty. Revision
LLM sees repeated failures and adds trivial fallback: `if value is None: return Reason(True, ...)`.

**Fix**: `_make_revision_prompt` has anti-drift rules. The co-reviser MUST detect
and reject any verifier containing these patterns:
```bash
grep -E "inferred from task|fixture limitation|accept as valid" 01_verifier.py
```

Any match = fake score. Never adopt such revisions.

This pattern was FIRST discovered in GIMP but affects ALL software.

## `_GeneratorContextManager` Bug (Global)

**Symptom**: `AttributeError: '_GeneratorContextManager' object has no attribute 'args'`
when running with `--task-workers > 1`.

**Root cause**: Python 3.12 `@contextmanager` instances are NOT reusable. If the
pipeline creates `lk = _NULL_CTX()` and uses it in two `with lk:` blocks, the
second entry crashes.

**Fix** (in `_generic_live.py`):
```python
# WRONG:
@contextmanager
def _NULL_CTX():
    yield

# CORRECT:
import contextlib
_NULL_CTX = contextlib.nullcontext  # IS reentrant
```

This bug affects ALL software when `task_workers > 1` but also when
`task_workers = 1` if the same null context is used twice.

## Instructions File

```
crawled_files/gimp/  → source image files for synthesis
task_synthesis/output/gimp/runs/<N>/instructions.json
```

## GIMP Score Reference (After 7 Bug Fixes, macOS)

| Task | score | Pass code status |
|------|-------|-----------------|
| badeducation | 0.40 | OK (selection cleared by pass code) |
| bbconewales | 0.14 | FAIL (contiguous-color wrong signature) |
| logogogh | 0.60 | FAIL (gimp-selection-to-path doesn't exist in 3.x) |
| logogolm | **1.00** | OK (grayscale conversion) |
| logogoqrs | **1.00** | OK (8 checkpoints all pass) |

## What Is NOT Captured

- Layer blend modes (requires specific Script-Fu probe not in current adapter)
- Layer visibility state (not in current `_PROBE_JS`)
- Selection boundary pixels
- Tool options (brush size, opacity during operation)
- GIMP 3.x display state (no Script-Fu access)
