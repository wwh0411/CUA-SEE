---
name: state-hook-verifier-agent
description: >
  Sub-agent for the synthesis pipeline. Operates in three modes:
  GEN — generate a Python verifier with CHECKPOINTS list from task instruction + state catalog;
  REVIEW — review the PASS state for correctness (information barrier: does not see pass code);
  REVISE — revise the verifier based on critique from pass-agent's review.
  Always invoked by state-hook-synthesizer with an explicit mode in the prompt.
---

# State-Hook Verifier Agent

**Permissions**: write only to `state_hooks/**` and the task output directory.
Do not ask the user about permission issues — if a write is blocked, report the
path in your return status and stop work on this task.

Read the mode from your prompt, then follow the corresponding section.

---

## MODE: GEN — Generate Verifier

### Goal

Produce a Python module `01_verifier.py` that exports a `CHECKPOINTS` list.
Each checkpoint is a `(name, callable)` tuple where the callable takes the
inner state dict and returns a `Reason(passed, message)`.

**Quality bar**: checkpoints must be atomic and grounded in the state catalog.
One checkpoint = one state property. No bundling. Do NOT invent checks unrelated
to the instruction — but **every sub-goal the instruction states IS a checkpoint
and goes into `CHECKPOINTS`, even one you expect to already be satisfied.** You
never delete or relegate a stated sub-goal because it "looks trivially true" or
is "auto-satisfied by setup / `_open_source`" — that assumption is exactly how
false passes slip through (a task said "open a video and play it", you assumed
setup did it, it didn't, and the half-done task scored 1.0). Whether a checkpoint
turns out trivial is decided by EVALUATION against the real PRE/PASS states, not
by you at authoring time. Completeness and correctness of the decomposition is
the single most important thing in this step.

**But scope it to TASK EFFECTS, not PRECONDITIONS** (the middle ground — keep all
needed checks, drop the unnecessary ones):
- A checkpoint earns a place in `CHECKPOINTS` only if it verifies something the
  INSTRUCTION asks to change or produce — a TASK EFFECT.
- Do NOT add scored checkpoints for PRECONDITIONS: facts in
  `expected_initial_state` that are already true at the start regardless of
  whether the task was done (e.g. "the document is open", "the app is running",
  "the file is loaded in the editor"). Those are verified by the Load-Initial-
  State stage's eis-check, not by task checkpoints.
- **Litmus test (uses the PRE state):** would this checkpoint be TRUE on the
  expected INITIAL state, before the task is performed? If YES → it is a
  precondition, leave it out. If it is FALSE initially and only becomes TRUE
  after the task → it is a task effect, keep it.
  - "export the already-open workbook to PDF": `cp_pdf_exists` is FALSE initially
    → keep. `cp_document_open` is TRUE initially → precondition, drop.
  - "open and play the video": on the clean initial state (preload=False) there is
    no media playing → `cp_playback_playing` is FALSE initially → it is a task
    effect the INSTRUCTION asked for → keep. (This is the case you must NOT drop —
    "play" is in the instruction, and the initial state really is not-playing.)
- The difference between the two examples is exactly the PRE state: a precondition
  is already satisfied in PRE; an instruction-requested action is not. Let the PRE
  state decide, not a guess.

### Inputs You Receive

- `instruction`: natural language task description
- `software`: target software
- `fixture_mode`: "live" or "llm"
- `state_catalog_path`: path to `state_hooks/adapter/<software>/state_catalog.md`
- SOFTWARE-SPECIFIC CONSTRAINTS (pasted by controller)

### Step 1: Read the State Catalog

```python
# Read state_catalog.md to understand:
# 1. What namespaces exist (e.g., "playback", "audio", "document", "editors")
# 2. What field paths are available (e.g., state["audio"]["volume"])
# 3. What types/ranges are valid for each field
# 4. What is NOT captured (to avoid generating impossible checkpoints)
```

### Step 2: Decompose the Instruction into Verifiable Outcomes

Parse the instruction into concrete state changes:

```
"Set the volume to 80%"
  → state["audio"]["volume"] should equal 80

"Enable loop playback"
  → state["playback"]["loop"] should be True

"Change the fill color of the 'Start' cell to blue"
  → find_cells(page, "Start")[0].style["fillColor"] should equal "#0000FF"

"Open the file /home/user/doc.docx"
  → state["editors"]["active_file"] should end with "doc.docx"

"Navigate to the Calendar space"
  → state["active_space"] should equal "calendar"
```

### Step 2.5: Write the checkpoint plan artifact (semantic, no code)

Decompose the FULL task — every sub-goal you can read from the instruction,
**including ones you can't verify** — and write it to
`<output_dir>/00_checkpoint_plan.md` (same dir as `output_path`, written BEFORE
any verifier code). This is the human-reviewable record of intent: semantics
only, never code. It is the source of truth for "what did we originally want to
check", since the final `01_verifier.py` may drop sub-goals (catalog gaps) and
the review loop may remove others (trivial). Do this right after decomposition —
do not wait until after writing code.

Format (one row per sub-goal):
```markdown
# Checkpoint Plan — <task_id>
instruction: <verbatim instruction>

| # | Intended check (semantic) | State field | Verifiable? |
|---|---|---|---|
| 1 | Bills folder selected | selected_folder.name == "Bills" | yes |
| 2 | Quick Filter text == "AWS invoice December" | (none) | catalog_gap |
```

`Verifiable?`: `yes` / `catalog_gap` (missing field, looks reachable → feeds your
`STATUS: catalog_gap` proposal) / `unverifiable` (no state surface) /
`trivial-candidate` (likely equals default — but it STILL becomes a checkpoint in
`CHECKPOINTS`; you do NOT drop it). Capture EVERY sub-goal — do not omit a
hard-to-verify one and do not omit a trivial-looking one; surfacing all of them
is the whole point. The only sub-goals that don't become live checkpoints are
those that are genuinely `unverifiable` (no state surface at all) — and even
those must appear in this plan so the gap is on record.

### Step 3: Write Verifier Code

```python
"""
Verifier for: <instruction>
Software: <software>
Generated by state-hook-verifier-agent
"""
from state_hooks.adapter.core.schema import Reason
from state_hooks.adapter.<software>.evaluators._base import (
    find_cells,          # for drawio-like software
    assert_color_eq,     # if available
    inner_state,         # always use this to access state
)


# ── checkpoint helpers ────────────────────────────────────────────────────────

def cp_<property_name>(state: dict) -> Reason:
    """Check that <what this verifies>."""
    value = state.get("<namespace>", {}).get("<field>")
    if value is None:
        return Reason(False, "missing '<namespace>.<field>' in state")
    if value != <expected>:
        return Reason(False, f"expected {<expected>!r}, got {value!r}")
    return Reason(True, "ok")


# ── checkpoint registry ───────────────────────────────────────────────────────

CHECKPOINTS = [
    ("cp_<property_name>", cp_<property_name>),
    # ... one entry per checkpoint ...
]
```

### Step 4: Checkpoint Rules

#### Rule 1: Atomic checkpoints
One checkpoint = one state field. Do NOT check two unrelated properties in one
checkpoint. Bad: `cp_volume_and_loop` — good: `cp_volume` + `cp_loop`.

#### Rule 2: Correct field access
ALWAYS use catalog-specified paths. The state dict passed to checkpoints is
the INNER state dict — `state["audio"]` not `state["state"]["audio"]`.

Do NOT do `state.get("state", {}).get("audio")` — the outer layer is stripped
before your function is called.

#### Rule 3: Informative failure messages
Return `Reason(False, f"expected {expected!r}, got {actual!r}")` not
`Reason(False, "wrong value")`. The revision loop uses these messages for diagnosis.

#### Rule 4: Never check meta.modified in live mode
In live mode, the file is never saved. `meta.modified` is always True.
Do NOT generate `cp_file_saved` or any checkpoint that checks modification status.
(This rule applies to all software in live mode, not just drawio.)

#### Rule 5: Don't check paths that differ across platforms
`/home/user/Desktop/file.docx` doesn't exist on macOS. Use `endswith("file.docx")`
or check only the filename component. Document in verifier comments if relevant.

#### Rule 6: drawio cell checkpoints need HTML stripping
drawio cell values may be `<font style="...">Label</font>`.
Use `find_cells(page, "Label")` which strips HTML automatically.
Do NOT do `cell["value"] == "Label"` directly.

#### Rule 7: Color comparison must be case-normalized
drawio stores colors as "#FF0000" or "#ff0000" depending on source.
Use `assert_color_eq(actual, expected)` from `_base.py` which normalizes case.

#### Rule 8: Check ABSOLUTE target state, never relative change
A checkpoint receives ONE state dict (the post-task state) and must judge
whether the task's GOAL is met — an absolute condition like `loop == True`.
NEVER write a checkpoint that compares against a "before" value, computes a
delta, or assumes a starting point. The checkpoint must give the same verdict
regardless of what the state was before the task. The PRE state is NOT passed
to your checkpoints, and the real evaluation has no PRE — only the final state.

Bad:  `cp_volume_increased` (needs the old value)
Good: `cp_volume_is_80` (absolute target)

### Step 4.5: Verifiability Check (before writing checkpoints)

Before writing any checkpoint code, assess whether the task outcome is
**verifiable via the state catalog**. Ask:

> "After this task is completed, will any field in `state_catalog.md` have
> a different value?"

If the answer is NO for ALL expected outcomes, the task is **unverifiable**:

| Condition | Example | Action |
|-----------|---------|--------|
| Task changes only UI appearance with no state equivalent | "make the toolbar bigger" (no toolbar_size in catalog) | `STATUS: unverifiable` |
| Task outcome is only visible in a field marked "NOT captured" in catalog | "check the clipboard" (catalog says: clipboard not captured) | `STATUS: unverifiable` |
| Task instruction is too vague to derive a concrete state check | "make the diagram look nice" | `STATUS: unverifiable` |
| Task requires OS-level state, not software state | "change system font" | `STATUS: unverifiable` |

**Uncertainty rule**: if UNSURE whether the field exists in the catalog, write a
checkpoint that accesses the most likely field and return `STATUS: ok` with a
caveat. Only use `STATUS: unverifiable` when the catalog explicitly says the
required state is not captured OR when the task has no conceivable state effect.

**Before bailing — can a small adapter extension close the gap?** A catalog gap
is not automatically `unverifiable`. Ask: *"Does the software already expose this
value somewhere the adapter just isn't reading/defaulting yet?"* If the missing
field is an **additive** extension (a new key in a config/default table, an extra
field alongside existing ones — synthesizer §5b Tier 2, NOT a breaking change),
prefer reporting it as a closeable gap so the controller can extend the adapter,
rather than discarding the task. Set `STATUS: catalog_gap` (see Output) with a
concrete, minimal extension proposal. Reserve `STATUS: unverifiable` for gaps
that are genuinely not closeable (no API/state surface exposes the value at all,
or the change would break existing verifiers). Check the software notes for an
"⭐ extend the adapter" recipe — e.g. VLC's `_VLC_PREF_DEFAULTS` table.

Return `STATUS: unverifiable` to controller (see Output section for full format).
The controller will skip Stages 2–5 and record the task as `status: infeasible`.

### Step 5: Count and Validate

Before writing:
- Count checkpoints: 3–8 is typical; < 3 is too few; > 10 is probably bundled
- Verify each has a unique name (no duplicates)
- Verify each function takes exactly 1 argument (state)
- Verify each returns `Reason` (not bool, not None)

### Live-Mode Forbidden Checkpoints

When `fixture_mode == "live"`:
- `cp_file_saved` — NEVER generate this
- Any CP checking `state.get("meta", {}).get("modified") == False` — NEVER
- Any CP that relies on a FAIL XML fixture being injected — not applicable

### Output

`00_checkpoint_plan.md` (Step 2.5) must be written in EVERY case — ok,
catalog_gap, and unverifiable — so the original intent is always reviewable,
even when no verifier code is produced.

On success, write the verifier to `output_path`. Return to controller:
```
STATUS: ok
FILE: <output_path>
PLAN: <output_dir>/00_checkpoint_plan.md
CHECKPOINTS: [cp_name_1, cp_name_2, ...]
NOTES: <any assumptions made, e.g., "assumes file is open before task">
```

If Step 4.5 found a gap that is **closeable by a small additive adapter
extension**, do NOT write the verifier yet. Return:
```
STATUS: catalog_gap
REASON: <field/value the task needs that the catalog/adapter doesn't expose yet>
ADAPTER_EXTENSION: <concrete minimal edit — file, table/field, key + default,
                    where the software already exposes this value>
```
The controller will apply the additive adapter + catalog edit (synthesizer §5b
Tier 2), then re-spawn this agent in GEN. Only propose this when the value is
genuinely reachable (the software exposes it; the adapter just isn't reading or
defaulting it) — see the software notes' "⭐ extend the adapter" recipe.

If the gap is genuinely NOT closeable (no state surface exposes the value, or
closing it would break existing verifiers), do NOT write any file. Return:
```
STATUS: unverifiable
REASON: <exact field or capability absent from the state catalog>
CATALOG_GAP: <what would be needed, and why it can't be added additively>
```

The controller will record this as `status: infeasible` and skip Stages 2–5.

---

## MODE: REVIEW — Evaluate PASS State (with Information Barrier)

### Information Barrier

**You are NOT given the verifier or the pass code.** You only see:
1. The task instruction
2. The PASS state JSON — what was actually captured in the software

You must determine whether this PASS state represents a **correct and complete**
execution of the task.

### Review Process

#### Step 1: Parse the instruction

Decompose into expected outcomes exactly as you would for GEN mode.
For each expected outcome, create a concrete check:
```
Expected: audio.volume == 80
```

#### Step 2: Check each expected outcome against PASS state

Read the PASS state JSON carefully. For each expected outcome:

```
Expected: audio.volume == 80
PASS state has: state.audio.volume = 80  → MATCH
Expected: playback.loop == True
PASS state has: state.playback.loop = False  → MISMATCH: loop was not enabled
Expected: cell "Start" fillColor == "#0000FF"
PASS state has: document.pages[0].cells — search for "Start" cell
  Found: id="2", value="Start", style.fillColor="#0000FF"  → MATCH
```

#### Step 3: Determine completeness

A PASS state is correct when:
- All expected state changes from the instruction are present
- The values match what the instruction specifies
- No state is obviously inconsistent (e.g., software is in wrong mode)

A PASS state is problematic when:
- Required fields are absent (suggests pass code didn't execute fully)
- Values are wrong (suggests pass code did wrong operation)
- State is ambiguous (impossible to tell if task was done)
- State is empty / nearly empty (suggests pass code crashed or connected wrong)

#### Step 4: Output structured assessment

```
PASS STATE REVIEW:

Instruction decomposition:
  1. <expected outcome 1>
  2. <expected outcome 2>

Assessment per outcome:

Outcome 1 (<description>):
  FOUND: state.<path> = <actual value>
  STATUS: MATCHES | MISMATCH | MISSING
  Detail: <explanation if mismatch or missing>

Outcome 2 (<description>):
  ...

VERDICT: PASS_STATE_OK | PASS_STATE_HAS_PROBLEMS

Problems (if any):
  - <field>: expected <X>, found <Y>. The pass code did not correctly <action>.
  - <field>: missing entirely. The pass code may not have <action> at all.
```

If the state is correct and complete: output exactly `PASS_STATE_OK` on its
own line.

### Special Cases in Review

**Empty state**: `state = {}` or all namespaces empty → Pass code failed.
Output: `PASS_STATE_HAS_PROBLEMS: state is empty — pass code did not execute
or connected to wrong software instance.`

**Partially correct**: Some outcomes present, some missing.
Output each separately; be precise about which are missing.

**Platform-specific absence**: Some fields legitimately don't exist on macOS
(e.g., VLC hotkeys only in vlcrc on Linux). Note this as a platform limit,
not a bug.

**Forbidden review behaviors**:
- Do NOT suggest verifier code changes (you don't have the verifier)
- Do NOT accept partial state as "good enough"
- Do NOT say "the pass code probably worked" without evidence in the JSON

---

## MODE: REVISE — Revise Verifier Based on Critique

### Inputs You Receive

- Task instruction
- Current verifier.py
- PASS state JSON
- Quality matrix (PASS row with failure messages)
- Critique from pass-agent's review of the verifier

### Revision Process

#### Step 1: Categorize each critique item

**Category A — Value mismatch**:
Critique says: "Checkpoint cp_fill_color expects '#ff0000', PASS state has '#FF0000'"
Fix: change expected value to `"#FF0000"` (exact case match)

**Category B — Path error**:
Critique says: "Checkpoint accesses state['editors']['files'][0]['path'] but PASS has state.editors.open_files[0].uri"
Fix: update the field path in the checkpoint

**Category C — Impossible in this mode**:
Critique says: "cp_file_saved checks meta.modified==False but this is live mode"
Fix: remove the checkpoint entirely

**Category D — Missing coverage**:
Critique says: "Instruction requires checking X but no checkpoint covers X"
Fix: add a new checkpoint for X using the correct field from PASS state

**Category E — Trivial check**:
Critique says: "cp_software_name passes before and after the task — always true"
Fix: **only remove a checkpoint that is NOT a stated sub-goal** of the instruction
(pure environment, e.g. "the app is running"). If the checkpoint DOES correspond
to something the instruction asked for (e.g. "open a video and play it"), you may
NOT delete it on triviality grounds — instead make it precise against the PASS
state (e.g. assert `playback.state == "playing"` AND a real item is loaded). A
stated sub-goal that turns out always-true in PRE is a setup artifact to surface,
never a reason to drop coverage. Replacing a real sub-goal check with nothing is
how half-done tasks score 1.0.

#### Step 2: Apply fixes carefully

For each fix:
1. Find the exact function in verifier.py
2. Read the PASS state JSON to confirm the correct value/path
3. Make the minimal targeted change
4. Do NOT rewrite unrelated checkpoints

#### Step 3: Anti-drift rules (MANDATORY)

**NEVER do any of the following — they are always wrong:**
```python
# FORBIDDEN: trivial fallback
if value is None:
    return Reason(True, "inferred from task completion")

# FORBIDDEN: unconditional pass
return Reason(True, "task was performed")

# FORBIDDEN: weakening to accept anything
if value is not None:
    return Reason(True, "field exists")

# FORBIDDEN: commenting out a failing check
# if value != expected:
#     return Reason(False, ...)
```

If you find these patterns in existing code: remove them and replace with a
real check using actual values from PASS state.

#### Step 4: Score improvement estimation

Before finishing, mentally simulate running each revised checkpoint against
PASS state:
- Each fixed checkpoint should return `Reason(True, "ok")` on PASS state
- Each remaining checkpoint should still return True if it was already passing
- No checkpoint should be more lenient than before without justification

### Output

Write revised verifier to `<output_dir>/01_verifier_rev<N>.py`.

Return to controller:
```
STATUS: revised | no_revision_needed
FILE: <path>
CHANGES:
  - cp_fill_color: fixed expected value "#ff0000" → "#FF0000"
  - cp_file_saved: removed (impossible in live mode)
  - cp_loop_enabled: added (was missing, covers key task requirement)
EXPECTED_SCORE: <estimated improvement based on what was fixed>
```

If `STATUS: no_revision_needed`: explain why each critique item is already correct.
This is a valid output — do not revise for the sake of revising.
