# Running the three evolution paths

Run commands from the repository root after editable installation. The README
provides starter commands; this page explains their inputs and handoffs.

## Benchmark path

The benchmark runner joins compatible cohort trajectories by task lineage,
preserves replicates, separates outcomes from execution validity, and writes a
manifest, jobs, and an atomic coverage registry. Each accepted proposal contains
`evolved_task.json`, `capability_profile.json`, `cohort_analysis.json`,
`analysis.md`, and `task_card.json`; runtime metadata is written separately.

Use a source-task directory for comparison of measurable obligations. The
strict semantic gate requires structured source/evolved obligations. It does
not establish arbitrary natural-language equivalence or guarantee that every
claimed feature gain is substantively harder. Review task semantics and run a
validated executable verifier before treating a proposal as an evaluated task.

The compact runner executes Codex using its configured authentication. Execute
model-backed runs inside an isolated experiment environment: generation can run
commands and write files, and automated runners support bypassing interactive
sandbox approval. Keep credentials outside generated artifacts.

## Diagnostic path

`--planner-only` collects source observations and asks the batch planner for
agent-specific dispatches. `--reuse-dispatch` consumes those rows without
replanning. Use `--previous-round` for each previous task-output root when
planning later rounds. `--n` limits pending worker jobs rather than truncating
the planner's evidence.

The planner produces a candidate manifest, batch summary/plan, capability
report, observations, and `dispatch.jsonl`. A successful worker produces a task,
profile, analysis, and task card. A rejected task records its reason explicitly.

Two isolated generation backends are available:

| Backend | Configuration |
| --- | --- |
| `codex-subscription` (default) | Saved ChatGPT/Codex CLI authentication; optional `--codex-home` |
| `openai-api` | `OPENAI_API_KEY` or `--api-key-file`; optional `OPENAI_BASE_URL` with a Responses-compatible API |

Supply `--model` with a model available to your selected backend. The runners
remove provider credential variables from the other backend and do not silently
fall back. Prefer environment variables or a key file over command-line key
values. Generated logs may contain prompts, paths, and source data.

## Verifier path

First bootstrap an executable round-zero source verifier against the native
OSWorld evaluator in your own desktop environment. This release includes state
adapters and synthesis/review specifications, but not the VM/controller-specific
bootstrap deployment. Retain clean replay, PRE/PASS, negative-fixture, and
independent-reset evidence for equivalence.

For later rounds, the verifier runner resolves source verifiers, reads evolved
requirements, and writes `01_verifier.py`, `evolution_report.md`, and
`evolution_result.json`. `--task-json` selects exact tasks; `--task-root` discovers
a batch. `--source-runs-root` and `--diagnostic-runs-root` identify previous
verifier generations. Use `--dry-run` to inspect resolution before model calls.

The source contract is transformed through KEEP, MODIFY, KEEP+FIX, REMOVE, and
ADD operations. Ground state fields against catalogs or captured snapshots;
unsupported requirements remain explicit gaps.

Static checks test syntax, imports, and the checkpoint interface. Behavioral
validation requires PASS and checkpoint-wise negative states. Independent pass
and verifier review must run in separate sessions with the specified information
barriers; it is not automatically supplied by the batch evolver.

For live PRE/PASS capture, `python -m state_hooks.synthesis.run --help` describes
the application, source file, bundle, and pass-code inputs. Application-specific
helpers and debug transports must be installed first. Use only your experiment
profiles and documents.

## Rollout handoff

Publish a task/verifier pair to your own OSWorld-compatible controller only after
setup and behavioral verification. Capture `traj.json`, `result.txt`, checkpoint
traces, and state snapshots for the next round. Keep coverage mode and validity
metadata alongside scores. This repository does not launch a production rollout
controller or ship the manuscript's campaign datasets.
