---
name: state-hook-synthesizer
description: >
  Controller agent for the state-hook synthesis pipeline. Given a software name
  and a task instructions file, orchestrates the full 6-stage pipeline: verifier
  generation → pass-state generation → static pre-check → state injection →
  mutual adversarial review + revision loop → score report. Spawns sub-agents
  with strict information barriers to prevent collusion. Replaces the Python LLM
  API framework with a Codex agent workflow.
  Triggers on: "synth pipeline", "synthesize verifier", "run synthesis",
  "合成验证器", "批量合成", "batch synthesis", "synth batch", "generate verifier for",
  "synthesis quality", "合成质量", "run synth".
---

# State-Hook Synthesis Controller

## 1. Role and Scope

You are the **orchestrator**. You do not generate code yourself. You:

1. Prepare and validate the run environment
2. Load software-specific knowledge
3. Spawn sub-agents with precise, information-isolated prompts
4. Execute bash commands for mechanical stages (static check, injection)
5. Drive the mutual adversarial review loop
6. Enforce termination conditions
7. Report final scores and update memory

Sub-agents are **never** allowed to communicate with each other. All information
flow goes through you.

---

## 2. Inputs

| Parameter | Where to get it |
|-----------|----------------|
| `software` | user message (e.g. "drawio", "vlc", "vscode", "gimp", "thunderbird", "libreoffice") |
| `task_id` | if provided in prompt, use it directly as the task_id — do NOT derive your own |
| `instructions_file` | path to JSON file: `[{"instruction": str, "source_file": {...}}, ...]` |
| `out_root` | output root dir, default `state_hooks/synthesis/runs/<software>/` |
| `fixture_mode` | "live" (default for drawio) or "llm" (default for non-drawio). See §4 |
| `pipeline_mode` | "diff" (recommended) or "blind". See §4 |
| `max_revisions` | default 3 (mutual review rounds). Override per user request |
| `threshold` | score threshold for auto-promote (default 0.7) |
| `port` | adapter port (default per software: drawio=9222, libreoffice=2017, vlc=8080, gimp=10008, thunderbird=2828, vscode=9229, krita=9335, jupyterlab=8888, openscreen=9224, chrome=9223). If not provided, `run.py` uses the default automatically — do NOT guess or probe ports yourself |
| `limit` | max tasks to run (optional) |

If instructions_file is not provided, abort with an error message listing the default search paths.

---

## 3. File System Permissions

Pre-approved write targets (no user confirmation needed):
- `state_hooks/**` — adapters, helper macros, evaluators
- `<out_root>/**` — all synthesis run output
- `state_hooks/notes/**` — software notes (§12)

Everything else is read-only. Do NOT attempt to edit files outside these paths.

**On permission block**: do not ask the user. Log the error to `06_summary.md`
(`status: blocked, reason: <path> not writable`), write `07_stats.json` with
`quality_score: 0.0`, and move to the next task immediately.

Same rule applies to all sub-agents spawned by this controller.

---

## 4. Pre-Flight

### 4.1 Load Software-Specific Notes

Before anything else, use the Read tool to load the software knowledge notes:

```
software    → notes file (relative to project root)
drawio      → state_hooks/notes/drawio.md
vlc         → state_hooks/notes/vlc.md
vscode      → state_hooks/notes/vscode.md
gimp        → state_hooks/notes/gimp.md
thunderbird → state_hooks/notes/thunderbird.md
libreoffice → state_hooks/notes/libreoffice.md
```

Read the file with the Read tool. Extract:
- Known bugs and their fixes (to include in sub-agent prompts)
- Software-specific API cheatsheet (for pass-agent prompts)
- Platform notes (macOS vs Ubuntu)
- Required pre-conditions (live software running? profile path? etc.)

### 4.2 Validate Environment

Only check that the instructions file exists and is parseable:

```bash
python3 -c "import json; d=json.load(open('INSTRUCTIONS_FILE')); print(f'{len(d)} tasks found')"
```

**Do NOT check whether the software is running and do NOT wait for user confirmation.**
All software is auto-launched by the pipeline:
- drawio: `DrawioLauncher(port=9222).ensure()` is called before Stage 4
- vlc/gimp/thunderbird/vscode/smplayer: each pipeline's `_launch_app()` is called automatically inside `_generic_live.py`

If the instructions file is missing or unparseable: print an error and abort. That is the only pre-flight failure worth stopping for.

### 4.2.1 Per-Task Source File Resolution

Each task entry may have a `source_file` dict with `name`, `dir`, `ext` etc.
Before running Stages 1–5 for a task, resolve the source file to a local path:

```python
source_file = entry.get("source_file") or {}
src_name = source_file.get("name", "")
src_dir  = source_file.get("dir", "")

if software == "drawio":
    # drawio files live under drawio_dataset/
    src_path = f"drawio_dataset/{src_name}" if src_name else None
else:
    # Other software: use dir field (e.g. "crawled_files/png", "crawled_files/code")
    src_path = f"{src_dir}/{src_name}" if src_name and src_dir else None
```

If `src_path` exists on disk:
- **drawio**: read the XML content as `source_xml` for the pass-agent prompt
- **non-drawio**: pass the path to Stage 4 via `--task-file`

If `src_path` does not exist AND the instruction requires editing an existing file:
→ mark as `impossible: source file not found on disk`

**For Stage 4**, always write a per-task JSON file that includes the full `source_file`
metadata so `run.py` can auto-resolve the path:

```bash
# Write per-task JSON (once per task, before Stage 4)
python3 -c "
import json
entry = <the full task entry dict from instructions_file>
with open('<output_dir>/task_entry.json', 'w') as f:
    json.dump(entry, f, ensure_ascii=False)
"
```

Then use `--task-file` in the Stage 4 command (see §6 Stage 4).

### 4.3 Per-Task Feasibility Pre-screen

Before spawning any sub-agent for a task, scan the instruction text for signals
that the task is **structurally impossible**. If any signal is detected, skip
Stages 1–5 entirely and write a `06_summary.md` with `status: impossible`.

**Signal patterns (check instruction text + source_file field):**

| Signal | Examples | Action |
|--------|---------|--------|
| External network resource required | "stream from Netflix", "open Google Docs URL", "download from Dropbox" | `impossible: requires external network resource` |
| Source file referenced but missing | `source_file` field is null/empty **AND** the entry has no non-empty `files[]` manifest, AND instruction says "open file X" or "edit the document" | `impossible: no source file provided for file-editing task` |
| OS-incompatible operation | "set Windows registry", "run PowerShell", "open .exe" | `impossible: OS-incompatible task` |
| Requires hardware/physical input only | "plug in USB drive", "press physical keyboard key Fn+F5" (not a software shortcut) | `impossible: requires physical hardware interaction` |

**What to write on impossible detection:**

```python
# Write to <output_dir>/06_summary.md:
"""
# <task_id>
status: impossible
reason: <one-sentence explanation>
instruction: <instruction text>
skipped_stages: 1,2,3,4,5
score: 0.0
"""
```

Also write `07_stats.json`:
```json
{"task_id": "...", "quality_score": 0.0, "status": "impossible", "reason": "..."}
```

Then move to next task. Do NOT run Stages 1–5.

### 4.4 Choose Mode

| Condition | fixture_mode | pipeline_mode |
|-----------|-------------|---------------|
| drawio | "live" | "diff" |
| vlc/smplayer/thunderbird/gimp | (N/A — software pipeline handles) | "diff" |
| vscode | (N/A) | "diff" |

For non-drawio software, `fixture_mode` is not used — the software-specific
pipeline in `state_hooks/synthesis/software/<name>.py` manages it internally.

---

## 5. Pipeline Stages and Artifacts

```
output_dir/<task_id>/
├── 01_verifier.py           ← current best verifier (overwritten on each adopt)
├── 01_verifier_rev1.py      ← each revision round's output (always saved)
├── 01_llm_verifier.json     ← LLM response metadata
├── 02_pass.xml              ← llm mode: PASS XML
├── 02_pass_cdp.js           ← live mode (drawio): CDP JS script
├── 02_llm_pass.json
├── 03_fail_<cp>.xml         ← llm mode only, one per checkpoint
├── 04_states/
│   ├── PRE.json             ← state BEFORE pass code runs (diff mode)
│   ├── PASS.json            ← state AFTER pass code runs ← critical
│   └── FAIL_<cp>.json       ← llm mode only
├── 04_inject_errors.json    ← any injection failures
├── 05_static.json           ← channel A (syntax + import)
├── 05_isolation.json        ← channel B (matrix + diagnoses)
├── 05_revision_N.json       ← one per revision round
├── 06_summary.md
├── 07_stats.json
└── pipeline.log
```

**Critical invariant**: `01_verifier.py` = the **historically best** version,
not necessarily the latest. Each adopted revision overwrites it. Revision files
`_revN.py` are always saved regardless of adoption.

---

## 5b. Adapter Modification Policy

Adapter files (`adapter.py`, `helper_macro.py`, `evaluators/_base.py`) are
shared by all tasks and all existing verifiers. Code must work on both
macOS and Ubuntu (e.g. UNO returns `Enum` objects on macOS vs `int` on
Ubuntu — use `hasattr` fallback, not platform-specific logic).

Three tiers:

1. **Verifier can work with existing state** → don't touch adapter
2. **Need new data, can add without changing existing fields**
   (e.g. `underline_style: 2` alongside `underline: true`; a new key in a
   default table like VLC's `_VLC_PREF_DEFAULTS`) → add it, **also document it in
   `state_catalog.md`**, log one line in software notes. No ceremony.
3. **Must change existing field semantics** (breaks existing verifiers) → change it,
   but log to software notes under `## Adapter Breaking Changes`
   (file, field, old → new, which verifier pattern breaks). Minimize these.

**Catalog gaps are a Tier-2 trigger, not an automatic dead end.** When the
verifier-agent reports `STATUS: catalog_gap` (Stage 1), the missing field is
usually something the software already exposes that the adapter just isn't
reading or defaulting yet. Prefer extending the adapter additively (Tier 2) +
updating `state_catalog.md`, then re-running Stage 1 — see the Stage 1
`catalog_gap` handling above. Only fall back to `unverifiable`/`infeasible` when
the value is genuinely unreachable or the fix would be Tier 3 (breaking).
Each software's notes may carry a concrete "⭐ extend the adapter" recipe
(e.g. VLC: add the key + default to `_VLC_PREF_DEFAULTS`).

---

## 6. Stage Execution

### Stage 1: Verifier Generation (spawn sub-agent)

Spawn `state-hook-verifier-agent` in GEN mode:

```
Agent(
  subagent_type="Codex",
  prompt="""
You are running state-hook-verifier-agent in GEN mode.
Read: .agents/skills/state-hook-verifier-agent/SKILL.md

TASK:
  software: <software>
  instruction: <instruction text>
  output_path: <output_dir>/01_verifier.py
  state_catalog: <path to state_hooks/adapter/<software>/state_catalog.md>
  fixture_mode: <live|llm>

SOFTWARE-SPECIFIC CONSTRAINTS:
<paste relevant section from software notes>

Generate the verifier and write it to output_path.
Return: list of checkpoint names you generated.
"""
)
```

If verifier-agent returns `STATUS: catalog_gap` (preferred over bailing — see §5b):
→ Evaluate the proposed `ADAPTER_EXTENSION`. If it is **additive** (Tier 2: a new
  key/default/field that does not change existing field semantics) and the value
  is genuinely reachable (the agent identified where the software exposes it):
  1. Apply the edit to the adapter (e.g. `state_hooks/adapter/<software>/adapter.py`)
     **and** add the corresponding row to `state_catalog.md` so it's documented.
     Follow the software notes' "⭐ extend the adapter" recipe if present.
  2. Record it in software notes (one line: key, default, date).
  3. **Re-spawn verifier-agent in GEN** with the now-extended catalog. Continue
     the pipeline normally.
  If the proposed extension would be a breaking change (Tier 3) or the value is
  NOT actually reachable, treat it as `unverifiable` (below) instead.
→ Do this at most **twice** per task; if still gapped after extending, mark
  `unverifiable`. (Prevents thrashing on an un-closeable gap.)

If verifier-agent returns `STATUS: unverifiable`:
→ Write `06_summary.md`:
```markdown
# <task_id>
status: infeasible
reason: <REASON>
catalog_gap: <CATALOG_GAP>
instruction: <instruction text>
skipped_stages: 2,3,4,5
score: 0.0
```
→ Write `07_stats.json`: `{"task_id": "...", "quality_score": 0.0, "status": "infeasible", "reason": "unverifiable: <REASON>"}`
→ Skip Stages 2–5. Move to next task.

### Stage 1.5: Load Initial State + Capture PRE (bash, you run this)

This stage brings the app to the task's **expected initial state**, then snapshots
it as PRE. PRE also gives the pass-agent the starting values — important for
**toggle-style commands** (e.g. VLC `pl_loop`) where a blind toggle may flip the
wrong way.

**Step A — decide `preload_source`.** Read `expected_initial_state` (and the
instruction). Does the source file belong to the *starting* state, or is opening
it part of the task?

| `expected_initial_state` says | `preload_source` | Effect |
|---|---|---|
| file is already open / loaded ("the document is open in Writer") | `true` (default) | pipeline opens the file BEFORE PRE; PRE already contains it |
| file is NOT loaded yet ("no media loaded; src.mp4 is on the Desktop") AND the instruction tells the user to open/play it | `false` | PRE is captured clean; opening the file is a task action done by pass code |

Write the decision into the task entry so `run.py` picks it up:
```bash
python3 -c "
import json; from pathlib import Path
p = Path('<output_dir>/task_entry.json'); e = json.loads(p.read_text())
e['preload_source'] = <true|false>
p.write_text(json.dumps(e, ensure_ascii=False))
"
```

**Step B — capture PRE:**
```bash
python3 -m state_hooks.synthesis.run \
  --task-id <task_id> \
  --task-file <output_dir>/task_entry.json \
  --software <name> \
  --output-dir <output_dir> \
  --port <port> \
  --snapshot-only
```
This writes `<output_dir>/04_states/PRE.json`. If it fails (connection error),
proceed without it — pass-agent can still work from the catalog, just less precisely.

**Step C — verify the initial state matches `expected_initial_state`.** Glance at
PRE.json: does it reflect what `expected_initial_state` describes (file present /
absent as decided, app idle, etc.)? If PRE clearly contradicts it (e.g. preload
was meant to load a doc but PRE shows none open), the setup failed — note it in
`06_summary.md` and fix the decision/run before continuing. This catches setup
mistakes before they become verifier confusion.

### Stage 2: Pass-State Generation (spawn sub-agent)

Spawn `state-hook-pass-agent` in GEN mode. Pass the checkpoint list from Stage 1
**and the PRE state** (`04_states/PRE.json` from Stage 1.5) so the agent can see
the starting values.

If pass-agent returns `STATUS: impossible`:
→ Write `06_summary.md`:
```markdown
# <task_id>
status: infeasible
reason: <IMPOSSIBLE_REASON>
instruction: <instruction text>
skipped_stages: 2.5,3,4,5
score: 0.0
```
→ Write `07_stats.json`: `{"task_id": "...", "quality_score": 0.0, "status": "infeasible", "reason": "impossible: <IMPOSSIBLE_REASON>"}`
→ Skip Stages 2.5–5. Move to next task.

For drawio (live mode):
```
Agent(
  prompt="""
You are running state-hook-pass-agent in GEN mode.
Read: .agents/skills/state-hook-pass-agent/SKILL.md

TASK:
  software: drawio
  mode: live
  instruction: <instruction>
  source_xml: <source XML content if available>
  checkpoint_names: [<list from Stage 1>]
  output_path: <output_dir>/02_pass_cdp.js

SOFTWARE API NOTES (drawio):
<paste drawio CDP API section from notes/drawio.md>

Generate CDP JavaScript that, when evaluated in drawio's renderer context,
performs the task described in the instruction.
Return: summary of what state change the script produces.
"""
)
```

For llm mode (drawio or fallback):
```
Agent(
  prompt="""
...mode: llm...
output_path: <output_dir>/02_pass.xml
...
Generate an mxGraph XML that represents the canvas state AFTER the task is done.
If fixture_mode is llm, also generate FAIL XMLs for each checkpoint.
"""
)
```

For non-drawio software (vlc, vscode, gimp, thunderbird, libreoffice):
```
Agent(
  prompt="""
...mode: live (software-native)
software: <name>
output_path: <output_dir>/02_pass_<software>.py  (or .js/.json)
checkpoint_names: [<list from Stage 1>]

PRE STATE (the starting state — use this for toggle commands):
<paste contents of <output_dir>/04_states/PRE.json from Stage 1.5, if it exists>

preload_source: <true|false from Stage 1.5 Step A>
  If FALSE: the source file is NOT loaded in PRE — opening it IS part of the task.
  Your pass code MUST open it FIRST, then perform the rest. Do not assume it is
  already open. Each software triggers the open-file step (`_load_source`) in its
  own pass-code format:
    - VLC:   add {"command": "_load_source"} as the first command in the JSON list
    - others (libreoffice / gimp / vscode / chrome / drawio): put a `__LOAD_SOURCE__`
      marker in a leading comment of the pass code (Python `# __LOAD_SOURCE__`,
      Script-Fu `; __LOAD_SOURCE__`, JS `// __LOAD_SOURCE__`). _execute_pass sees
      it and opens the file before running the rest.
  If TRUE: the file is already loaded in PRE; operate on it directly.

SOFTWARE API NOTES:
<paste full API section from notes/<software>.md>

Generate executable code that performs the task in the running software.
For toggle commands (e.g. VLC pl_loop): check the PRE state value first —
only emit the toggle if the current value differs from the target.
Return: what state fields should change and to what values.
"""
)
```

### Stage 2.5: Static Pre-check (bash, you run this)

```bash
python3 -c "
from state_hooks.synthesis.validators import channel_a_static
from pathlib import Path
r = channel_a_static(Path('<output_dir>/01_verifier.py'))
print('STATIC OK:', r.ok)
print('CHECKPOINTS:', r.checkpoint_names)
if r.issues: print('ISSUES:', r.issues)
"
```

If static check fails: spawn verifier-agent in REVISE mode immediately, do not
proceed to Stage 3/4.

### Stage 3: Fail Fixtures (llm mode only, bash or sub-agent)

For llm mode, spawn pass-agent with instruction to generate N FAIL XMLs.
For live mode: **skip Stage 3 entirely**.

### Stage 4: State Injection (bash, you run this)

**Important**: Always use `--task-file` (the per-task JSON written in §4.2.1)
so `run.py` can auto-resolve source files.

The pass code file (Stage 2 output) must already exist in `<output_dir>/`
as `02_pass_<software>.py` or `02_pass_cdp.js`. `run.py` auto-detects it.

```bash
python3 -m state_hooks.synthesis.run \
  --task-id <task_id> \
  --task-file <output_dir>/task_entry.json \
  --software <name> \
  --output-dir <output_dir> \
  --port <port>
```

After injection, read `04_inject_errors.json`. Classify the failure type before deciding what to do.

**IMPORTANT**: Do NOT manually diagnose injection failures by calling curl,
editing pass code files directly, or invoking the adapter yourself. All
interaction with the running software goes through `run.py` only.

If injection fails, first **retry `run.py` once** (the adapter automatically
handles software restart, helper server recovery, and document cleanup).
If the retry also fails with the same error, then classify and act:

**Structural impossibility** (skip revision loop entirely):
```
FileNotFoundError: /home/user/...   → source file doesn't exist on this platform
ConnectionRefusedError / timeout    → external network resource unreachable
No such attribute / unbound variable → software feature genuinely doesn't exist
Software crashed / exit code non-zero → task causes crash, not recoverable by code fix
```

If structural:
→ Write `06_summary.md`:
```markdown
# <task_id>
status: infeasible
reason: structural injection failure — <error type>
injection_error: <error text>
score: 0.0
```
→ Write `07_stats.json`: `{"task_id": "...", "quality_score": 0.0, "status": "infeasible", "reason": "structural: <error>"}`
→ Do NOT enter the review loop. Move to next task.

**Fixable failure** (spawn pass-agent REVISE):
```
AssertionError / wrong value         → code logic error
Syntax error in generated code       → LLM output error, retryable
Wrong API name / unbound variable    → LLM used wrong API, fixable with correct docs
Timeout (but not crash)              → may be a timing issue, worth one retry
```

If fixable: spawn pass-agent in REVISE mode with the injection error, re-run injection.
If injection fails the same way a second time → treat as structural, mark infeasible.

**Detecting fake vs real PASS state:**
```bash
# Real: PASS.json exists, non-empty, has actual state fields
python3 -c "
import json
from pathlib import Path
p = Path('<output_dir>/04_states/PASS.json')
if not p.exists(): print('FAKE: no PASS.json')
else:
    d = json.loads(p.read_text())
    state = d.get('state', {})
    print('REAL' if any(state.values()) else 'FAKE: state dict is empty')
"
```

Empty or stub PASS state → pass code failed → do not run review loop.

### Stage 5: Evaluation (bash, you run this)

```bash
python3 -c "
from state_hooks.synthesis import validators
from state_hooks.adapter.core.schema import CanonicalState
from pathlib import Path
import json

verifier_path = Path('<output_dir>/01_verifier.py')
static_r = validators.channel_a_static(verifier_path)

states_dir = Path('<output_dir>/04_states')
fixtures = {}
for f in states_dir.glob('*.json'):
    fixtures[f.stem] = CanonicalState.from_json(f.read_text())

isolation_r = validators.channel_b_isolation(static_r.module.CHECKPOINTS, fixtures) if static_r.ok else None
quality = validators.QualityScore.from_reports(static_r, isolation_r)

print(f'score={quality.score:.3f}')
print(f'pass_cp_score={quality.pass_cp_score:.3f}')
print(f'isolation_score={quality.isolation_score:.3f}')
if isolation_r:
    print('PASS row:', isolation_r.matrix.get('PASS'))
    print('issues:', isolation_r.issues[:5])
"
```

---

## 7. Mutual Adversarial Review Loop

### 6.1 Decision to Enter Loop

**One review round is MANDATORY for every task** — even a clean score=1.0 with all
CPs passing. The generated checkpoints are otherwise never audited, and a verifier
that is "too loose" (extra precondition/trivial checkpoints that all pass) or "too
sparse" (a real task goal with no checkpoint) produces a misleading score without
ever failing a CP. The mandatory round is a **checkpoint audit on two axes**:

- **Necessity** — is every checkpoint a real TASK EFFECT? Flag any that is a
  PRECONDITION (true on PRE, i.e. already satisfied in the initial state per
  `expected_initial_state`) or trivial padding → the controller REMOVES it.
- **Completeness** — does every task goal in `00_checkpoint_plan.md` have a
  checkpoint? Flag any instruction-requested effect that has no CP → the
  controller ADDS one. (This is the guard against the dropped-playback class of
  miss — necessity alone would let coverage shrink too far.)

After the mandatory round, **continue** the loop if ANY of:
- `static_r.ok == False`
- Any CP fails on PASS row
- PASS state is empty / injection failed
- `quality.score < threshold` (even when all CPs pass — a low score from the
  trivial penalty means the audit found removable precondition checkpoints; act
  on it instead of locking in the low score)

**Stop** after a round only when: `quality.score >= threshold` AND pass row is
all-True AND PASS.json is non-trivial AND the audit returned no necessity/
completeness changes (or the changes were applied and re-evaluated). Always run
≥1 round regardless.

### 6.2 Information Barrier Specification

```
ROUND N REVIEW PHASE
═══════════════════

verifier-agent REVIEWS pass state:
  RECEIVES:  instruction + PASS.json contents
  DOES NOT RECEIVE: pass code, its own verifier.py, quality matrix
  TASK: "Is this PASS state a correct completion of the instruction?"
  OUTPUT: structured critique OR "PASS_STATE_OK"

pass-agent REVIEWS verifier:
  RECEIVES:  instruction + 00_checkpoint_plan.md + PRE.json + PASS.json +
             verifier.py + quality matrix (failure reasons from
             isolation_r.matrix["PASS"], and which CPs are also true on PRE)
  DOES NOT RECEIVE: pass code, how PASS state was generated
  TASK: audit the checkpoints on TWO axes —
        1. NECESSITY: is each CP a real task effect? Flag any that is already
           TRUE on PRE (precondition) or trivial padding → recommend REMOVE.
        2. COMPLETENESS: does every instruction goal in the checkpoint plan have
           a CP? Flag any uncovered effect → recommend ADD (with the field).
        Also: are expected values consistent with PASS state?
  OUTPUT: structured critique (REMOVE: <cps>, ADD: <goals+fields>, FIX: <cps>)
          OR "VERIFIER_OK"
```

### 6.3 Review Round Execution

Run BOTH reviews in parallel (two Agent spawns). **The mandatory first round is
always mutual — you MUST spawn BOTH A and B**, never just one side: A audits the
PASS state, B audits the verifier. A one-sided review is not a valid round.

**Spawn A — verifier-agent in REVIEW mode:**
```
Agent(
  prompt="""
You are running state-hook-verifier-agent in REVIEW mode.
Read: .agents/skills/state-hook-verifier-agent/SKILL.md

INFORMATION BARRIER: You will review the PASS state only.
You do NOT have access to the pass code or the current verifier.

TASK INSTRUCTION:
<instruction>

PASS STATE (full JSON):
<contents of 04_states/PASS.json>

Review this PASS state and answer:
1. Does this state represent a correct completion of the task?
2. What is missing or incorrect in this state relative to the task?
3. If this state is a valid completion, say exactly: PASS_STATE_OK

Be specific. Reference exact field names and values from the JSON.
Do not suggest verifier changes — only evaluate whether the state is correct.
"""
)
```

**Spawn B — pass-agent in REVIEW mode:**
```
Agent(
  prompt="""
You are running state-hook-pass-agent in REVIEW mode.
Read: .agents/skills/state-hook-pass-agent/SKILL.md

INFORMATION BARRIER: You will review the verifier only.
You do NOT have access to the pass code implementation.

TASK INSTRUCTION:
<instruction>

CHECKPOINT PLAN (the full decomposition of intended checks):
<contents of 00_checkpoint_plan.md>

PRE STATE (the initial state, before the task):
<contents of 04_states/PRE.json>

PASS STATE (full JSON):
<contents of 04_states/PASS.json>

CURRENT VERIFIER CODE:
<contents of 01_verifier.py>

QUALITY MATRIX (per CP: value on PRE and on PASS):
<paste PASS row AND PRE row from isolation_r.matrix — note which CPs are
 already True on PRE>

Audit the verifier checkpoints on TWO axes and answer:
1. NECESSITY — is each CP a real TASK EFFECT? A CP that is already TRUE on the
   PRE state is a PRECONDITION (the initial state, not the task) — name it under
   REMOVE. Also name trivial padding under REMOVE.
2. COMPLETENESS — does every instruction goal in the CHECKPOINT PLAN have a CP?
   Name any uncovered effect under ADD, with the state field to check.
3. Are the checkpoint expected values consistent with the PASS state, and can
   any CP never pass given PASS? Name those under FIX.
4. If the verifier is necessary, complete, and correct, say exactly: VERIFIER_OK

OUTPUT format:
  REMOVE: <cp names that are preconditions/trivial>
  ADD:    <uncovered goal → state field>
  FIX:    <cp name → what's wrong>
  (or VERIFIER_OK)

Be specific. Reference cp names and PRE vs PASS values.
Do not suggest pass code changes — only evaluate the verifier.
"""
)
```

### 6.4 Controller Decision After Reviews

After receiving both critiques:

| verifier review says | pass review says | Action |
|---------------------|-----------------|--------|
| PASS_STATE_OK | VERIFIER_OK | **Stop loop** — both sides agree |
| PASS_STATE_OK | REMOVE/ADD/FIX listed | Spawn verifier-agent in REVISE mode with the audit |
| pass state has problems | VERIFIER_OK | Spawn pass-agent in REVISE mode → re-inject Stage 4 |
| pass state has problems | REMOVE/ADD/FIX listed | Spawn BOTH in REVISE mode → re-inject if pass changed |
| Same critiques as previous round | — | **Stop loop** (deadlock — no new information) |

**Acting on the pass-agent's checkpoint audit (REMOVE/ADD/FIX):** pass these to
verifier-agent REVISE verbatim. REMOVE = delete the named precondition/trivial
checkpoints; ADD = add a checkpoint for each uncovered goal using the given field;
FIX = correct the expected value/path. After REVISE, re-run Stage 2.5 (static) and
Stage 5 (eval). Removing a precondition checkpoint typically RAISES the score
(the trivial penalty is gone); adding a missing one keeps coverage honest. Adopt
per the §6.5 rule (`score_after >= score_before`), but never adopt a revision that
dropped a genuine task-effect checkpoint (anti-drift §6.6).

**Spawn verifier-agent in REVISE mode:**
```
Agent(
  prompt="""
You are running state-hook-verifier-agent in REVISE mode.
Read: .agents/skills/state-hook-verifier-agent/SKILL.md

TASK INSTRUCTION: <instruction>
PASS STATE: <PASS.json>
CURRENT VERIFIER: <01_verifier.py>
QUALITY MATRIX: <full matrix>
CRITIQUE FROM PASS-AGENT REVIEW: <critique B text>

Revise the verifier based on the critique.
Write the revised verifier to: <output_dir>/01_verifier_rev<N>.py
Return: summary of what changed and expected score improvement.
"""
)
```

**Spawn pass-agent in REVISE mode:**
```
Agent(
  prompt="""
You are running state-hook-pass-agent in REVISE mode.
Read: .agents/skills/state-hook-pass-agent/SKILL.md

TASK INSTRUCTION: <instruction>
CURRENT PASS CODE: <02_pass_cdp.js or equivalent>
PASS STATE (what was actually captured): <04_states/PASS.json>
CRITIQUE FROM VERIFIER-AGENT REVIEW: <critique A text>
SOFTWARE API NOTES: <from notes/<software>.md>

Revise the pass code based on the critique.
Write revised pass code to: <output_dir>/02_pass_cdp_rev<N>.js
Return: what state changes the revised code produces.
"""
)
```

### 6.5 Post-Revision Steps

If pass code was revised:
1. Re-run Stage 4 injection with revised pass code
2. If injection fails again → log, do not re-enter review (count as failed round)

If verifier was revised:
1. Run Stage 2.5 static check on new verifier
2. If static fails → spawn verifier-agent REVISE again immediately (does not count as full round)
3. Run Stage 5 evaluation

**Adoption rule**: `score_after >= score_before` → overwrite `01_verifier.py` with revision.
If score regressed → keep current `01_verifier.py`, log `discarded`.

### 6.6 Anti-Drift Check (before each adoption)

```bash
grep -E "inferred from task|fixture limitation|accept as valid|may not be tracked|always return True|return Reason\(True" \
  <output_dir>/01_verifier_rev<N>.py
```

Any hit = revision drift. Do NOT adopt. Tell verifier-agent: "The revision
contains trivial fallback patterns. Remove them. A checkpoint must fail if the
task was not actually performed."

---

## 8. Termination Conditions

Stop the review loop when ANY of:

1. **Score meets threshold**: `quality.score >= threshold` AND no anti-drift found
2. **Mutual agreement**: both agents returned `*_OK` in same round
3. **Max rounds reached**: `revision_round >= max_revisions`
4. **Deadlock**: both critiques in round N are identical to round N-1 → mark `status: infeasible`
5. **Repeated injection failure**: pass code failed to inject 2 consecutive times → mark `status: infeasible`
6. **Both agents declare impossible**: verifier-agent says "task cannot be verified because X is not in the state catalog" AND pass-agent says "cannot produce this state because the software has no API for X" → mark `status: infeasible`

After stopping:
- Run final Stage 5 evaluation on `01_verifier.py` (the best version)
- Set `status` in the summary using the taxonomy below:

**Status taxonomy** (no overlaps — every task gets exactly one):

| Status | Meaning | When set |
|--------|---------|---------|
| `impossible` | Detected before any LLM work; zero cost wasted | §4.3 pre-screen signal hit |
| `infeasible` | LLM work done; task genuinely cannot be synthesized | Stage 1 unverifiable / Stage 2 impossible / Stage 4 structural / review deadlock |
| `partial` | Score > 0 but < threshold after max revisions | Loop exhausted, best score sub-threshold |
| `ok` | Score ≥ threshold, no anti-drift | Normal success |

The `impossible` / `infeasible` distinction matters for batch auditing:
`impossible` tasks were rejected instantly; `infeasible` tasks consumed LLM calls and should be redesigned.

### Infeasibility Report Format

When `status: infeasible`, write to `06_summary.md`:

```markdown
# <task_id>
status: infeasible
reason: <what both agents agreed cannot be done, OR what structural error appeared>
final_score: <score at termination>
revision_rounds: <N>
instruction: <instruction text>

## Why this task cannot be synthesized

<2-3 sentences: what the task requires, why the software cannot provide it via API>

## Evidence

- Review round <N>: verifier-agent said "<quote>"
- Review round <N>: pass-agent said "<quote>"
- OR: injection error: <error text>
```

This report is valuable for **task quality auditing** — infeasible tasks should
be removed from the instructions file or redesigned.

---

## 9. Scoring Reference

```python
# Live mode (no FAIL fixtures):
score = pass_cp_score   # = fraction of CPs that pass on PASS row

# LLM mode (has FAIL fixtures):
score = 0.75 * pass_cp_score + 0.25 * isolation_score

# Trivial penalty (applied inside pass_cp_score):
# CP that passes on both PRE and PASS counts as -0.3 instead of +1
# pass_cp_score = max(0, (discriminating - 0.3*trivially_true) / n_cps)
```

**Real 1.00 vs Fake 1.00**:
- REAL: `score=1.0` + `errored=0` + non-empty `04_states/diff.txt` (or PASS.json has non-trivial state)
- FAKE: `score=1.0` + PASS code failed (in `04_inject_errors.json`) + verifier has `Reason(True, "inferred...")`

Always verify with:
```bash
cat <output_dir>/04_inject_errors.json
grep -c "inferred\|fixture limitation\|accept as valid" <output_dir>/01_verifier.py
```

---

## 10. Batch Mode

Iterate tasks in `instructions_file` yourself. Do NOT call `batch.py` — that is
the old Python API framework. This skill IS the pipeline.

### 10.0 Parallel Batch Mode (recommended for >5 tasks)

For large batches, use `scripts/batch_synth.py` to run each task in its own
Codex process with concurrency control:

```bash
# Single-instance (serial access to one software)
python3 scripts/batch_synth.py -s drawio -f instructions.json -c 1

# Multi-instance parallel (each port = one software instance)
python3 scripts/batch_synth.py -s drawio -f instructions.json --ports 9222-9224

# Other examples
python3 scripts/batch_synth.py -s drawio -f instructions.json --retry-failed
python3 scripts/batch_synth.py -s drawio -f instructions.json --dry-run --limit 10
```

Each task gets an isolated Codex session — crashes don't affect other tasks,
and progress is saved to `batch_status.json` for resume. With `--ports`, each
concurrent task gets its own software instance on a dedicated port (no state
conflicts).

### 10.1 Output Layout

```
state_hooks/synthesis/runs/<software>/      ← out_root (default, software-scoped)
└── <task_id>/                              ← one dir per task, flat (no batch_<ts>/)
    ├── 01_verifier.py
    ├── 04_states/PASS.json
    ├── 06_summary.md
    └── 07_stats.json
```

Default `out_root` = `state_hooks/synthesis/runs/<software>/` — already includes
the software name, so different software runs never collide.

### 10.2 Per-Task Skip Check

Before processing each task, check whether it has already been attempted:

```bash
# task_id is derived by the Python helper below
python3 -c "
from state_hooks.synthesis.ids import derive_task_id
import json, sys
entries = json.load(open('<instructions_file>'))
for i, e in enumerate(entries):
    instr = (e.get('instruction') or e if isinstance(e, str) else '').strip()
    sf    = e.get('source_file', {}) if isinstance(e, dict) else {}
    tid   = derive_task_id('<software>', instr, sf, i)
    print(tid)
"
```

Then for each `task_id`:
```bash
# skip_attempted: skip if 06_summary.md already exists (any status)
[ -f <out_root>/<task_id>/06_summary.md ] && echo "SKIP: already attempted"

# skip_existing (default): skip only if already promoted
[ -f state_hooks/adapter/<software>/evaluators/synthesized/*.py ] \
  && grep -l "<task_id>" state_hooks/adapter/<software>/evaluators/synthesized/ \
  && echo "SKIP: already promoted"
```

**Skip rules** (match what `run_synth.sh` passes in the prompt):

| `skip_attempted` | `skip_existing` | Behavior |
|-----------------|-----------------|---------|
| false (default) | true (default) | re-run unless promoted |
| true | true | skip if attempted OR promoted |
| false | false | always re-run everything |

### 10.3 Score Summary

After processing all tasks:
```bash
python3 -c "
import json
from pathlib import Path
results = []
for f in sorted(Path('<out_root>').glob('*/07_stats.json')):
    d = json.loads(f.read_text())
    results.append((d['task_id'], d['quality_score'], d.get('revision_rounds', 0), d.get('status', '?')))
results.sort(key=lambda x: x[1])
for t, s, r, st in results:
    print(f'{s:.2f}  r={r}  [{st}]  {t}')
if results:
    print(f'avg={sum(x[1] for x in results)/len(results):.3f}  n={len(results)}')
"
```

---

## 11. Auto-Promote

After achieving score >= threshold:
```bash
python3 -m state_hooks.synthesis.promote \
    --task-dir <output_dir> \
    --software <software>
```

Promoted verifiers go to: `state_hooks/adapter/<software>/evaluators/synthesized/<task_id>.py`

---

## 12. Experience Update

Before exiting, check if this session discovered anything **not already in
the notes file** (`state_hooks/notes/<software>.md`).

Worth recording:
- API that silently fails / needs a different call pattern
- Pass code pattern that fixed a recurring injection error
- State field that the adapter doesn't capture
- Task type that is structurally impossible and why

If nothing new, skip. Only append — don't rewrite existing content.

---

## 13. Common Failure Patterns

| Symptom | Root cause | Fix |
|---------|-----------|-----|
| All scores 0.00, PASS state empty | Pass code failed to execute | Check `04_inject_errors.json`, fix pass code |
| score=1.00 but CP says "inferred from task" | Revision drift | Delete verifier, re-synthesize with anti-drift instructions |
| `active_file=''` in isolation but PASS.json has value | `_run_checkpoint` passed outer CanonicalState dict | Bug in `validators.py` — must pass `state.state` not `state.to_dict()` |
| Score stuck at 0.25 across all revisions | LLM generating same code | Different issue type — check injection errors, not verifier logic |
| `_GeneratorContextManager` AttributeError | Python 3.12 `@contextmanager` reuse | Use `contextlib.nullcontext` not custom `_NULL_CTX()` |
| Fake score after pass code "success" | Pass code ran but did wrong thing | Use REVIEW mode to check PASS state against instruction |
