---
name: benchmark-evolver
description: "Evolve OSWorld benchmark tasks from aligned Kimi, Seed, and Gemini trajectories. Improve the benchmark across rounds by pushing the measurable capability frontier and expanding software-feature or evaluation-capability coverage, while keeping tasks natural, feasible, verifiable, model-neutral, and linked to their source lineage. Use for benchmark evolution, cohort trajectory analysis, difficulty calibration, coverage expansion, and transfer-with-escalation task design."
---

# Benchmark Evolver

## Goal

Evolve a benchmark so that each round has greater measurement power than the previous round.

Optimize two benchmark-level objectives:

1. `difficulty_frontier_growth`: add tasks that demand stronger, more precise, more integrated, or more state-aware behavior.
2. `coverage_growth`: expand the union of software features and evaluation-capability dimensions measured by the suite.

Treat these as round-level objectives, not a per-task conjunction. Every selected task must contribute to at least one objective without materially weakening the other. Across the selected round, require evidence of both difficulty-frontier growth and coverage growth.

Use cohort trajectories to calibrate task demand, not to define the benchmark around one model. Produce outcome-based, coherent tasks with uniquely observable final states.

## Breadth Definition

Measure breadth on two independent primary surfaces:

1. `feature_coverage`: exact `software × taxonomy category × operation` cells. This measures which application functions the benchmark exercises.
2. `capability_coverage`: `capability dimension × intensity` cells using the seven calibrated dimensions from `diagnostic-task-evolver`: `scale_consistency`, `precision_control`, `target_grounding`, `state_dependent_reasoning`, `procedure_following`, `feature_integration`, and `verification_and_control`.

Keep action exposure as a separate auxiliary surface using canonical action families such as click, type, menu navigation, dialog entry, drag, scroll, and numeric widgets. Do not count action exposure as a capability dimension.

Coverage grows when the selected round adds at least one previously absent feature cell or capability-intensity cell. Count exact set additions, not repeated mentions of an already-covered cell.

## Why Preserve a Lineage Anchor

Preserve the source task's `lineage_anchor`: the core semantic goal or capability that makes the evolved task meaningfully comparable with its source.

Do not preserve every source detail. Exact values, targets, secondary conditions, scale, feature context, and supporting subgoals may be replaced, removed, or reorganized when that produces a more natural or informative task.

The lineage anchor matters because prior trajectories only calibrate the evolved task when a meaningful demand remains connected. Without an anchor, the result is a new unrelated task rather than an evolution, and paired cross-round analysis becomes invalid.

## Transfer

`transfer` means changing the instance, target, values, context, or state structure while testing the same underlying capability. Plain transfer measures generalization but does not imply greater difficulty.

Use only `transfer_and_escalation`: preserve the underlying capability, change the context, and add at least one measurable demand or coverage dimension. Record exactly what transfers and exactly what escalates. Do not select a purely horizontal transfer candidate.

## Required Reference

Before reading trajectories, read `references/evidence-and-output-schema.md` completely and use its schemas.

## Inputs

Prefer `osgym-evolve run` for batch execution. Run it with `--dry-run` before a campaign.

For the default `kimi`, `seed`, and `gemini` cohort, pass one shared trajectory directory with `--traj-dir`. With `--traj-layout auto`, accept both `<root>/<agent>/round<N-1>` and `<root>/round<N-1>/<agent>`. Target `e1` or `1` reads `round0` trajectories.

- `agent_runs` or `cohort_manifest`: evaluated agent ids mapped to trajectory roots.
- `task_id`: optional source task id.
- `round`: target round `e1`, `e2`, ...
- `n`: maximum selected source tasks.
- `expected_agents`: default `['kimi', 'seed', 'gemini']`.
- `minimum_observed_agents`: default `1`.
- `minimum_clean_agents`: default `1`.
- `pass_threshold`: default `0.99`.
- `fail_threshold`: default `0.01`.
- `max_steps`: execution budget used for feasibility calibration.
- `coverage_report`: prior-round suite coverage report.
- `coverage_registry`: current-round shared coverage registry inherited from the previous round.
- `coverage_dispatch`: runner-assigned feature or capability-intensity target for this job.
- `previous_rounds`: earlier evolved task roots and profiles.
- `feature_taxonomy_dir`: default `resources/benchmark-evolver/taxonomies`.
- `output_dir`: default `evolve_benchmark/<round>`.
- `mode`: `deep` or `batch`.

Preserve exact agent id, model id, environment, evaluator version, and run id from the manifest.

## Outputs

For each selected task, write:

```text
evolve_benchmark/<round>/<evol_id>/
  evolved_task.json
  capability_profile.json
  cohort_analysis.json
  analysis.md
  task_card.json

evolve_benchmark/<round>/coverage_registry.json
```

Derive ids by stripping a terminal `-eN` and appending the target round. Never create `-e1-e2` chains.

## Evidence Rules

1. Preserve every replicate; never select only the best run.
2. Separate evidence integrity from agent success. A valid zero score is clean evidence.
3. Treat reaching `max_steps` as clean censored evidence unless another runtime failure dominates it.
4. Mark checkpoint, controller, environment, provider, missing-result, and corrupt-trajectory failures explicitly.
5. Never use one agent's reasoning text, coordinate error, shortcut, or transient UI failure as the sole motivation.
6. Compare agents only when task setup, software version, evaluator semantics, and budget are compatible.
7. Keep structural, cohort-consensus, cohort-disagreement, and agent-specific evidence separate.
8. Require a feasible setup and a uniquely observable verifier target.

## Workflow

### 1. Join and normalize the cohort

Join runs by canonical source task id. Record missing agents and retain all compatible observations.

For every run, normalize:

- score and outcome class;
- clean, confounded, or invalid evidence status;
- step count and termination;
- checkpoint results, first-pass points, and regressions;
- setup, evaluator, and comparison validity;
- available trajectories, snapshots, and screenshots.

An agent is clean when it has at least one clean run. A new clean rerun restores eligibility but does not erase earlier evidence-quality failures.

### 2. Read trajectory evidence

For every clean run, read the result, full checkpoint history, termination, semantic action summary, and initial/final state when available.

In deep mode, inspect the initial state, final state, first divergence between agents, checkpoint pass/regression transitions, retries, and one complete successful path when available.

Do not infer failures solely from model reasoning text.

### 3. Diagnose the source task

Compute:

- observed, clean, unclean, and missing agents;
- all episode outcomes and per-agent scores;
- median and range of scores and steps;
- common mastered subgoals and shared failures;
- disagreement, path diversity, regressions, and confounds;
- evidence confidence.

Classify using all clean evidence:

| Cohort class | Default definition | Evolution use |
|---|---|---|
| `universal_easy` | all clean agents pass and at least 2 are clean | strong evidence for difficulty growth |
| `mostly_mastered` | at least 2 clean agents pass, not unanimous | moderate difficulty growth or combined growth |
| `single_clean_pass` | exactly 1 clean agent is present and passes | gentle structurally grounded growth |
| `discriminating` | mixed results without two clean passes | controlled boundary refinement, coverage, or transfer-and-escalation |
| `universal_hard` | no clean pass | cautious coverage expansion or structurally grounded boundary refinement |
| `unstable` | outcomes or checkpoints are strongly non-monotonic | use structural evidence conservatively and lower confidence |
| `confounded` | zero clean agents remain | reject for insufficient valid evidence |

Performance controls escalation strength; it does not determine benchmark value by itself.

### 4. Measure current coverage

Read the software taxonomy and prior-round coverage report. Record:

- exact source feature operations;
- operations already covered by this lineage and the suite;
- globally under-covered adjacent operations;
- capability-intensity cells already active in the source and suite;
- uncovered or under-covered cells that can be activated naturally and verified independently;
- auxiliary action exposure without treating it as agent ability.

Measure coverage primarily over the selected round. Do not force every task to add a feature. A difficulty-focused task may keep coverage stable; a coverage-focused task may keep overall difficulty stable but must not materially reduce it.

Keep each task coherent and usually within three related feature leaves.

Use the shared round registry to coordinate parallel workers:

1. Initialize it from the previous round's committed coverage.
2. Refresh it before selecting a coverage candidate and atomically claim the exact cell with `osgym-evolve coverage claim`; never edit the JSON directly.
3. On a claim conflict, choose another coherent candidate or switch to difficulty growth.
4. Let the runner commit a validated claim or release it when the task fails or does not realize coverage.

### 5. Generate candidates

Generate exactly four candidates when feasible:

1. `difficulty`: raise one or two measured capability demands while keeping feature scope coherent.
2. `coverage`: add one natural under-covered feature or evaluation-capability dimension while maintaining overall difficulty.
3. `transfer_and_escalation`: change the instance or context and add a measurable demand or coverage dimension.
4. `combined`: increase difficulty and add one coherent coverage element.

Use mechanism labels:

| Label | Lever |
|---|---|
| A | dependent procedure/action complexity |
| B | exact value precision |
| C | cross-feature combination |
| D | navigation indirection; use sparingly |
| E | state/order dependency and preservation constraints |
| F | repetition/scale across targets |
| G | read-before-act and derived values |
| H | semantic target disambiguation |
| I | verification and conditional correction |
| J | feature or evaluation-capability coverage expansion |

Each candidate must include:

- evolved instruction and `growth_mode`;
- lineage anchor and how it remains comparable;
- capability deltas and an overall difficulty assessment;
- source and added coverage;
- assigned coverage target and whether it was realized;
- estimated minimum UI steps and budget ratio;
- verifier requirements for every evolved subgoal;
- structural, consensus, disagreement, and agent-specific support;
- expected cohort movement and feasibility risks;
- `single_agent_dependency=false` for selection.

### 6. Choose the growth focus

Treat the runner's `coverage_target` and the cohort evidence as decision inputs, not as an unconditional instruction.

1. Prefer `difficulty` when the source is broadly mastered and a stronger demand can be added naturally and verified reliably.
2. Prefer `coverage` when further escalation would be arbitrary, brittle, or incoherent, and an under-covered cell can be added without lowering overall difficulty.
3. Prefer `combined` when one coherent change realizes an assigned coverage cell and also raises a calibrated demand.
4. Use `transfer_and_escalation` only when changing context is necessary for a useful generalization test and the escalation is independently measurable.

Choose between the two breadth surfaces as follows:

- Prefer a feature cell when the taxonomy operation is adjacent to the source workflow, absent from prior suite coverage, available in the environment, and independently verifiable.
- Prefer a capability-intensity cell when adding another software operation would be an unrelated graft, while a missing diagnostic capability demand can be activated naturally in the existing workflow.
- When both are feasible, prefer the cell with lower prior-round coverage, stronger verifier observability, and better semantic fit with the lineage anchor, in that order.
- Decline the assigned cell when it would make the task unnatural; record the reason and either realize another uncovered cell or choose a difficulty-focused candidate.

The final choice is still determined by the hard gates and candidate score below. Coverage dispatch coordinates the round; it does not override task quality.

### 7. Apply the per-task growth gate

Select a task only when:

- `lineage_anchor_preserved=true`;
- `difficulty_non_regression=true`;
- `difficulty_growth=true` or `coverage_growth=true`;
- its final state is uniquely observable;
- its estimated minimum-step ratio is at most `0.85`;
- its rationale is model-neutral and not based on one transient failure.

Allow individual capability dimensions to decrease when the task changes emphasis, but require a documented tradeoff and no material decrease in overall task demand. Do not treat the sum of subjective capability scores as sufficient proof; also compare dependent subgoals, precision, state coupling, minimum actions, and verifier obligations.

For `difficulty` and `combined`, require a clear positive overall difficulty movement. For `coverage`, require a non-empty exact coverage delta and stable overall difficulty. For `transfer_and_escalation`, require both an explicit transfer mapping and a positive escalation delta.

### 8. Score and select

Score each axis from 1–5:

```text
final_score =
  0.20 * feasibility
+ 0.20 * verifiability
+ 0.15 * calibrated_difficulty
+ 0.15 * coverage_gain
+ 0.15 * model_neutrality
+ 0.15 * naturalness
```

Hard-reject a candidate when it encodes coordinates or one model's preferred path, combines unrelated features, depends on unavailable authentication/internet/premium access, exceeds the step budget, lacks a unique verifier target, or fails the per-task growth gate.

Select the highest score. Within `0.15`, prefer model neutrality, then coverage gain, then feasibility.

### 9. Validate round-level objectives

After selecting the batch, aggregate all selected task cards and require:

- at least one task with `difficulty_growth=true`;
- at least one task with `coverage_growth=true`;
- positive aggregate movement in measured task demand;
- a strict increase in the union of exact feature operations or evaluation-capability dimensions;
- no coverage gain that exists only through unrelated feature grafting.

If either round-level objective is missing, revise candidate selection using the remaining valid candidates. Do not make every task satisfy both objectives merely to satisfy the round.

### 10. Construct and profile the task

Write a natural outcome-based instruction. Avoid coordinates, prescribed UI paths, model/tool assumptions, unresolved external information, and unavailable dependencies.

Score source and evolved demand from `0–5` on the seven calibrated dimensions:

- `scale_consistency`
- `precision_control`
- `target_grounding`
- `state_dependent_reasoning`
- `procedure_following`
- `feature_integration`
- `verification_and_control`

Record positive and negative deltas, accepted tradeoffs, overall difficulty movement, primary dimensions, and supporting dimensions. Scores describe task demand, not agent quality.

Write `capability_profile.json` with schema `benchmark_capability_profile.v2`. Use only the seven canonical dimensions in `source_scores`, `evolved_scores`, and `deltas`; never emit the legacy ten-dimension task-evolution rubric in a new benchmark artifact. Include rubric-anchored raw factors and evidence for both source and evolved scores under `scoring_evidence`, following the exact typed factor and capability-intensity row contracts in `references/evidence-and-output-schema.md` without arrays or field aliases. Keep historical scores only under `legacy_scores`; they do not contribute capability coverage.

When reading legacy profiles, map stable fields using the diagnostic rubric and rescore ambiguous fields from the instruction, setup, and verifier. Do not treat navigation hiddenness as a capability; record it as a confound.

Use exact taxonomy category and operation strings. Record source coverage, evolved coverage, and coverage delta. For a new evaluation-capability dimension, record its source/evolved level, new demand, and executable verifier requirement.

Preserve the canonical working config unless the evolved task needs a new artifact. Write one evaluator requirement per evolved subgoal. Keep `evaluator.status=proposal_pending_verifier` until executable checks exist.

### 11. Save and report

Write the five required artifacts using the reference schema. Include all runs, evidence quality, cohort diagnosis, all candidate scores, selected growth mode, lineage anchor, capability tradeoffs, coverage delta, verifier requirements, and deterministic `benchmark_gate`.

In `analysis.md`, show per-agent outcomes side by side. Never collapse them into one synthetic trajectory.

## Batch Mode

In batch mode, still read score, termination, checkpoint validity, and source metadata for every observed agent. Screenshots may be omitted when unavailable, but record the evidence limitation.

Apply the same evidence policy, per-task growth gate, candidate scoring, and round-level aggregation. Do not fall back to single-agent rules because one trajectory is easier to read.

## Quality Checklist

- [ ] The skill goal is benchmark measurement growth, not model-specific failure exploitation.
- [ ] All replicates are retained and evidence integrity is separated from outcome.
- [ ] Source setup, evaluator semantics, and budget compatibility are checked.
- [ ] Structural, consensus, disagreement, and agent-specific evidence remain separate.
- [ ] Each selected task preserves a meaningful lineage anchor, not every source detail.
- [ ] Each selected task grows difficulty or coverage without material difficulty regression.
- [ ] Transfer candidates include an explicit escalation and are not purely horizontal.
- [ ] The selected round grows both aggregate difficulty and aggregate coverage.
- [ ] Every evolved subgoal has an executable verifier requirement.
- [ ] Tasks remain coherent, feasible, uniquely observable, and model-neutral.
- [ ] Output remains `proposal_pending_verifier` until executable checks exist.
