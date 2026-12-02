---
name: verifier-evolver
description: Evolve exactly one existing state-hook verifier for one evolved OSWorld task JSON. Use when Codex is given an explicit evolved_task.json, output_dir, and source_verifier_path, including legacy task_evolution tasks and diagnostic evolve_diagnose tasks. Requires a readable source verifier, preserves verifier lineage, maximizes observable evaluator.requirement coverage, records approximation gaps, optionally uses trajectory evidence, and performs verifier static validation. Do not use this skill to synthesize a verifier from scratch or as a batch scanner; bootstrap missing round-0 verifiers first.
---

# Single-Task Verifier Evolver

Process exactly one task. Never scan a task root, select multiple tasks, or update a
round-level summary. The caller owns discovery, concurrency, retries, and resume.

## Inputs

Require:

- `task_json`: exact path to one `evolved_task.json`.
- `output_dir`: exact directory for this task's outputs.
- `source_verifier_path`: an existing, readable `01_verifier.py`. This input is
  mandatory for evolution. `NONE` is accepted only so the skill can emit a
  structured error instead of guessing or synthesizing a replacement.

Accept:

- `source_evaluator_path`: the round-0 OSWorld task/evaluator JSON, or `NONE`.
  Treat it as semantic evidence only; it is not state-hook Python code.
- `traj_dir`: previous-version rollout root, or `NONE`.
- `software`: caller-resolved software. Validate it against the task.
- `round`: caller-resolved `eN` round. Validate it against the task.

If either required input is missing, stop without scanning for a substitute.

## Outputs

Always create `output_dir` and write:

- `evolution_report.md`: requirement coverage, source decisions, schema evidence,
  and validation results.
- `evolution_result.json`: machine-readable terminal status.

When at least one meaningful target subgoal is safely verifiable, also write:

- `01_verifier.py`: executable state-hook verifier.

Use this result schema:

```json
{
  "schema_version": "verifier_evolution_result.v1",
  "task_id": "<exact target task id>",
  "software": "<canonical task software>",
  "round": "eN",
  "mode": "evolve",
  "status": "ready|blocked_unverifiable|error",
  "coverage_mode": "full|partial|none",
  "source_verifier_path": "<path or null>",
  "source_evaluator_path": "<path or null>",
  "verifier_path": "<path or null>",
  "checkpoint_names": [],
  "requirements_total": 0,
  "requirements_covered": 0,
  "unverifiable_requirements": [],
  "validation": {"syntax": false, "contract": false, "static": false},
  "error_code": "<missing_source_verifier or null>",
  "error": "<precise error message or null>"
}
```

Write `status=ready` when `01_verifier.py` contains at least one meaningful,
schema-grounded checkpoint and passes all validation steps. Use
`coverage_mode=full` when all requirements are covered and
`coverage_mode=partial` when one or more requirements are intentionally omitted
because current observable state cannot support a sound checkpoint. Partial
coverage is rollout-ready: this benchmark verifier is an explicit approximation,
not a formal proof system. Preserve every omission in `unverifiable_requirements`
and in the report; never hide or overclaim it.

Use `status=blocked_unverifiable`, `coverage_mode=none`, and no generated verifier
only when zero meaningful target checkpoints can be implemented. Never emit an
unconditional or invented checkpoint merely to avoid a block.

If `source_verifier_path` is `NONE`, missing, not a file, or unreadable, stop
before requirement design or code generation. Write `evolution_report.md` and an
`evolution_result.json` with `mode=evolve`, `status=error`,
`error_code=missing_source_verifier`, `verifier_path=null`, and all validation
gates false. Do not copy patterns from unrelated verifiers and do not generate a
new `01_verifier.py`. This error is repairable by bootstrapping/publishing the
source verifier and rerunning the same task.

## Step 1: Validate the Source and Normalize the Task Contract

Validate `source_verifier_path` first. It must name one readable regular file.
On failure, emit the structured `missing_source_verifier` error described above
and stop. `source_evaluator_path` is never a substitute for this required Python
source verifier.

Read `task_json` completely. Resolve:

```text
task_id = task.id
source_task_id = task.original_task.id
                 or task.capability_profile.source_task_id
software = caller software
           or task.capability_profile.software
           or task.related_apps[0]
           or task.snapshot
round = caller round
        or task.diagnostic_design.round
        or task.capability_profile.round
        or terminal task-id suffix -eN
```

Normalize known aliases:

- `libreoffice calc` -> `libreoffice_calc`
- `libreoffice writer` -> `libreoffice_writer`
- `libreoffice impress` -> `libreoffice_impress`
- `base_setup` is not software; prefer capability profile or related apps.

Map the three LibreOffice apps to adapter catalog `libreoffice`. Other software
normally uses its own adapter directory.

Reject mismatches between caller-provided and task-derived `task_id`, software,
or round. Record the mismatch as `status=error`; do not guess.

## Step 2: Build the Requirement Checklist

Treat these sources in priority order:

1. `task.evaluator.requirements` when it is a non-empty list. This is the
   authoritative verifier contract for diagnostic tasks.
2. Every independently testable clause in `task.instruction`.
3. `task.evolution_analysis.new_operations_required` only as supplemental
   legacy evidence; never require this field.

Read `task.evaluator.verifier_notes` when present. Use it as design guidance, not
as permission to weaken a requirement.

Write a table in `evolution_report.md` before writing code:

| # | Requirement | Observable state/artifact | Planned checkpoint | Status |
|---|-------------|---------------------------|--------------------|--------|

Give every requirement one of: `covered`, `partially_observable`, or
`unverifiable`. Do not silently omit side-effect constraints such as "leave all
other paragraphs unchanged". An unverifiable requirement is a documented
coverage gap, not by itself a reason to block the whole task.

## Step 3: Ground Against the Real State Schema

Read the complete catalog at:

```text
state_hooks/adapter/<adapter>/state_catalog.md
```

Also inspect similar existing verifiers when useful. State paths must be grounded
in the catalog or a concrete captured snapshot. Never invent a path from the task
wording.

Do not edit adapters or catalogs in this skill. Concurrent batch workers may run
at the same time. If a required fact is absent from observable state and cannot be
checked through an already-supported filesystem/artifact surface, classify it as
unverifiable, retain it as an explicit coverage gap, and continue implementing
the observable requirements. Block only when no meaningful target checkpoint
remains.

Keep verifier logic separate from snapshot transport and application lifecycle.
If snapshot acquisition fails before checkpoints run—for example because VLC
HTTP, GIMP Script-Fu, or Thunderbird Marionette is unavailable—report an
adapter/runtime-setup gap; do not hide it in verifier fallback logic. For tasks
that close or restart the application, confirm that the existing transport can
recover or use an already-supported offline artifact. Never fabricate state when
neither surface is available.

Forbidden substitutes:

- unconditional `Reason(True, ...)`;
- checking only that a field/file exists when an exact value is required;
- treating setup or initial state as task completion;
- comparing POST to an unavailable runtime "before" value;
- inferring pixels, visual direction, content, or ordering from a filename;
- dropping a requirement because it is difficult to observe.

## Step 4: Load Optional Trajectory Evidence

If `traj_dir` is `NONE`, record that trajectory evidence was unavailable.

Otherwise use `source_task_id` as the lookup key. Support:

```text
<traj_dir>/<source_task_id>/<run>/checkpoints.jsonl
<traj_dir>/<source_task_id>/checkpoints.jsonl
```

If several runs exist, read the final non-empty JSON line of each
`checkpoints.jsonl` and aggregate per-checkpoint pass/fail evidence. Use snapshots
to confirm paths when present. A failing agent rollout does not by itself prove a
verifier bug.

## Step 5: Evolve the Source Verifier

Always use `mode=evolve`. The source verifier has already been proven readable
in Step 1.

Read the source verifier completely. Compare the original instruction with the
target instruction and the authoritative requirement checklist. For every source
checkpoint choose exactly one action:

- `KEEP`: unchanged requirement and sound schema.
- `MODIFY`: same requirement with changed expected value or target.
- `KEEP+FIX`: requirement remains but concrete schema evidence proves the source
  path/logic is wrong.
- `REMOVE`: source requirement is absent from the target.

Design an `ADD` checkpoint for every uncovered target requirement. Record every
decision in `evolution_report.md`.

When `source_evaluator_path` is present, read it completely. Extract the original
evaluator's intended facts, result files, tolerances, and conjunction semantics as
lineage evidence. Do not copy its getter/metric configuration into
`CHECKPOINTS`, do not import it as Python, and do not assume its schema exists in
CanonicalState. The evolved task's `evaluator.requirements` remains authoritative
when the old evaluator and new requirements differ.

Do not pretend an OSWorld evaluator JSON is Python source. It can clarify lineage,
but all implementation changes must evolve the required source verifier.

If some requirements remain `unverifiable`, produce a partial verifier for the
observable requirements and report `status=ready`, `coverage_mode=partial`.
Write `blocked_unverifiable` only if every meaningful target requirement is
unverifiable and no target checkpoint can be produced.

Use bounded, non-blocking artifact inspection:

- For SQLite artifacts that the live application may lock, prefer the remapped or
  captured artifact. Open direct reads with a read-only immutable URI
  (`mode=ro&immutable=1`), `timeout=0`, and `PRAGMA query_only=ON`; fail quickly
  instead of accumulating SQLite's default lock waits.
- For PNG or other image-content checks, use the project's proven Pillow/NumPy
  path. Do not implement pure-Python byte-by-byte or pixel-by-pixel decoding, or
  any unbounded decode/scan loop inside a checkpoint.

## Step 6: Write the Verifier

Use the exact target id:

```python
TASK_ID = "<task.id exactly>"
TERMINAL_EVALUATOR = "state_hook"
```

An evolved task has a new authoritative requirement contract. Never inherit
`TERMINAL_EVALUATOR = "native_osworld"` from a hybrid round-0 source: that
native evaluator scores the original task, not the evolved task. If only part of
the new contract can be expressed against CanonicalState, emit a partial
state-hook verifier instead of falling back to the original evaluator.

Include a module docstring containing the full target instruction, source task id,
software, round, mode, and checkpoint evolution summary.

Each checkpoint must:

- accept one argument `(state: dict)`;
- return `state_hooks.adapter.core.schema.Reason`;
- fail with a specific expected-versus-actual message;
- check a distinct task effect;
- be registered exactly once in `CHECKPOINTS`.

Prefer 2-8 checkpoints. More are allowed only when the authoritative requirement
list cannot be covered without them. Do not combine unrelated requirements merely
to satisfy a numerical limit.

## Step 7: Validate Before Ready

Run all three gates:

1. Syntax: `python3 -m py_compile output_dir/01_verifier.py`.
2. Contract: parse/import the module and verify exact `TASK_ID`, a non-empty
   `CHECKPOINTS` list, unique names, callable functions, and no unconditional-pass
   or inference fallback patterns.
3. Static: run `state_hooks.synthesis.validators.channel_a_static` and require
   `ok=True`.

Also verify mechanically that every emitted checkpoint maps to an observable
target requirement, every target requirement is explicitly classified, and at
least one requirement is covered. Full coverage is preferred but is not required
for `ready`; partial coverage must be declared as `coverage_mode=partial`.
Reject lock-waiting SQLite access, slow handwritten image decoders, unbounded
loops, and verifier fallbacks that mask adapter/runtime-setup failures. Record an
adapter/setup gap explicitly when snapshot transport fails before checkpoint
execution; such a failure is not repaired by weakening or bypassing a checkpoint.

On any failure, revise and rerun the gates. If the failure cannot be repaired,
remove a newly generated verifier, write `status=error`, and record the precise
failure. Never report ready based only on Codex's final message.

Write `evolution_result.json` only after the verifier and report are complete and
all three gates have passed, using an atomic temporary-file rename when the
execution surface supports it. The batch runner may mechanically recover a
missing terminal JSON after an interrupted Codex session only when it can repeat
all three validation gates and parse the complete numbered requirement-coverage
table from `evolution_report.md`. It must never infer full coverage merely from a
present `01_verifier.py`; incomplete or ambiguous reports remain non-terminal and
must be revised or rerun.

## Completion Message

Return only a concise terminal summary containing:

- task id, software, and mode;
- result status;
- verifier path and checkpoint names when ready;
- blocked requirements when not ready;
- `evolution_result.json` path.
