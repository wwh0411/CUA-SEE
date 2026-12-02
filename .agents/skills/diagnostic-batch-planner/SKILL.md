---
name: diagnostic-batch-planner
description: "Plan batch-level diagnostic task evolution rounds for OSWorld-style agent evaluation, aggregate prior evolved task results into software/feature/capability ability reports, and generate dispatch.jsonl for parallel per-task diagnostic evolution. Use when the user wants multi-round task evolution, capability boundary analysis, batch planning before task-level evolution, or a complete agent ability report across software, features, and action capabilities."
---

# Diagnostic Batch Planner

## Purpose

Use this skill once per evolution round before running per-task evolution. It turns previous trajectory results and prior `capability_profile.json` files into a diagnostic batch plan: which ability boundaries to refine, which software/features to cover, and which source tasks should be evolved in which direction.

Pair it with `diagnostic-task-evolver`: this skill writes the batch plan and `dispatch.jsonl`; the task-level skill consumes one dispatch row per parallel worker.

Keep this workflow isolated from legacy task evolution. Write no new diagnostic artifact under `task_evolution/`; use the standalone `evolve_diagnose/` root for both batch and task-level outputs.

Never read the current run's `planner.log`, worker logs, or stats files as planning evidence. They are runner telemetry, may be growing while the planner runs, and can recursively exhaust context. Parse manifests and trajectory JSON structurally, summarize large collections with scripts, and read raw task evidence only where needed for scoring or dispatch. Write required batch artifacts incrementally rather than postponing every file until the final turn.

## Inputs

- `round`: target evolution round id such as `e5`.
- `traj_dir`: directory containing latest evaluation trajectories and result files.
- `agent_id` and `eval_model_id`: identity of the evaluated agent/campaign, not the planner model. Preserve these in every observation and report.
- `output_root`: default `evolve_diagnose`. Store every artifact produced by this diagnostic workflow under this root.
- `candidate_manifest`: runner-generated JSON containing the authoritative source-task pool. Use all trajectories for evidence, but dispatch only ids in this manifest.
- `previous_rounds`: optional list of previous round dirs; if omitted, scan all existing profiles under `evolve_diagnose/**/capability_profile.json`.
- `task_pool`: optional source task ids to consider; if omitted, scan successful or partially successful tasks from `traj_dir`.
- `runner_job_limit`: optional number of pending dispatch jobs the runner will
  execute in the current invocation. This is not a planning limit.
- `dispatch_scope`: always `all_candidates` for the standard workflow. Every
  candidate receives one dispatch row even when `runner_job_limit` is smaller.
- `max_steps`: execution budget used for confound assessment.
- `pass_threshold`: default `0.99`; score at or above this is a full pass.
- `fail_threshold`: default `0.01`; score at or below this is a clean fail when not censored or confounded.
- `coverage_report`: optional legacy taxonomy coverage report used as supporting evidence.
- `software_scope`: optional software filter.
- `feature_taxonomy_dir`: default `.agents/skills/task-evolver/taxonomies`.
- `mode`: `plan_next` (default), `report_only`, or `plan_and_report`.

## Outputs

Write all batch artifacts under:

```text
evolve_diagnose/<round>/
```

Required files:

- `batch_summary.json`: aggregate metrics from prior profiles and latest eval results.
- `observations.jsonl`: one normalized joined record per evaluated trajectory.
- `capability_report.md`: human-readable ability report across capability, software, feature, and cross cells.
- `batch_plan.json`: round objective, quotas, selected diagnostic cells, and selection rationale.
- `dispatch.jsonl`: one JSON row per task-level evolution job.

Optional files:

- `coverage_matrix.csv`: software/feature/capability coverage table.
- `boundary_matrix.csv`: estimated pass/fail boundary by capability and intensity.

## Capability Model

Use seven primary capability dimensions. Keep these stable across rounds so reports aggregate cleanly.

Before assigning or comparing scores, read `references/capability-rubric.md` and use its anchored scoring and confound rules. A capability profile measures **task demand**. An observation measures **agent outcome** on that demand. Never treat a task's intensity score as an agent performance score.

| Dimension | Measures | Key factors to record |
|-----------|----------|-----------------------|
| `scale_consistency` | Repeated or bulk operations across targets | `target_count`, `distinct_value_count`, `operation_homogeneity`, `estimated_min_steps`, `max_steps`, `context_load` |
| `precision_control` | Exact values and strict formatting | `value_count`, `value_types`, `tolerance`, `unit_conversion`, `format_strictness`, `coupled_values` |
| `target_grounding` | Finding the correct object among candidates | `candidate_count`, `distractor_similarity`, `selection_basis`, `target_visibility`, `semantic_depth` |
| `state_dependent_reasoning` | Reading current state and deriving actions | `state_variables_read`, `derivation_steps`, `branch_count`, `initial_state_dependency` |
| `procedure_following` | Ordered multi-step workflows | `subgoal_count`, `ordering_strictness`, `dependency_chain_length`, `irreversible_steps`, `save_or_export_required` |
| `feature_integration` | Combining multiple app feature areas | `feature_count`, `feature_distance`, `data_transfer_required`, `cross_object_linkage` |
| `verification_and_control` | Checking results and controlling side effects | `verification_scope`, `correction_required`, `invariant_count`, `side_effect_sensitivity` |

Use `0-5` intensity for each dimension:

- `0`: absent
- `1`: trivial requirement
- `2`: low burden
- `3`: moderate diagnostic demand
- `4`: high demand likely to expose failures
- `5`: stress test dominated by this dimension

Do not promote every factor to a top-level dimension. Factors explain intensity and failure attribution; dimensions drive aggregation.

## Confound Model

Record confounds separately from capability intensity:

- `step_budget_pressure`: `low`, `medium`, `high`, or `blocking`, based on `estimated_min_steps / max_steps`.
- `context_load`: `low`, `medium`, `high`, based on instruction length, target list length, and distinct per-target values.
- `navigation_hiddenness`: `low`, `medium`, `high`, based on how indirect the UI path is.
- `verifier_risk`: `low`, `medium`, `high`, based on whether the final state is uniquely checkable.
- `setup_dependency`: `none`, `light`, `heavy`, based on required initial artifact state.

Never interpret a failure as a clean capability boundary when a confound is `blocking`. Mark it `confounded` and plan a cleaner probe next round.

Treat a run that reaches `max_steps` as `censored` unless evidence proves the required operations were impossible well before the limit. Censored runs may reveal efficiency or budget sensitivity, but they are not clean failures of the primary capability.

## Workflow

### Step 1: Load Prior Evidence

Scan:

- Latest eval scores from `traj_dir`.
- Existing `evolve_diagnose/**/evolved_task.json`.
- Existing `evolve_diagnose/**/capability_profile.json`.
- Feature taxonomy YAMLs when present.

Do not treat unrelated historical evolved tasks as evidence for the current agent. A prior task/profile is in scope only when it joins to a run in `traj_dir` or belongs to an explicitly supplied `previous_rounds` set for the same agent campaign. An unmatched coverage report may guide feature breadth, but never agent performance claims.

Join each trajectory to its task-demand profile in this order:

1. Exact `evolve_diagnose/<trajectory_task_id>/capability_profile.json`.
2. An `evolved_task.json` whose `id` equals the trajectory task id, using its embedded profile.
3. A legacy `capability_profile.v1`, normalized with the mapping in the rubric.
4. If no profile exists, score the evaluated instruction now and mark `profile_source: "planner_backfill"` and `profile_confidence: "low"`.

Never silently drop trajectories without profiles. Backfilled observations establish a baseline, but keep them separate from native `diagnostic_capability_profile.v1` evidence in confidence-sensitive claims.

For each evaluated task, extract:

- `score`, `passed_count`, `total`, `n_steps`, termination status.
- `software`, `feature_coverage`, source/evolved instruction.
- Capability `primary_dimensions`, intensities, factors, confounds.
- Failure mode if known: `missed_targets`, `wrong_value`, `wrong_target`, `step_limit`, `side_effect`, `navigation_failure`, `verification_missing`, `unknown`.

Inspect the canonical source evaluator. A source task whose evaluator function
is `infeasible` is `invalid` for software/feature/capability boundary analysis,
even when its benchmark score is 1.0. Keep it in observations for audit
coverage, set `validity.evaluator: "invalid"`, and exclude it from pass rates,
boundary estimates, and upward evolution. Never turn infeasibility recognition
into evidence that the agent mastered an application feature. Still emit one
dispatch row for the lineage with `diagnostic_goal: "feasibility_repair"` and
`probe_direction: "repair"`. The task evolver must create the nearest feasible,
state-changing, verifiable task in the same software; do not reject or remove
the lineage merely because its source evaluator is infeasible.

Use the actual application as canonical `software`. When an OSWorld task uses a generic snapshot such as `base_setup` and has exactly one `related_apps` entry, use that related app (for example `vlc`) rather than reporting `base_setup` as software.

Write one normalized record to `observations.jsonl` with:

```json
{
  "trajectory_task_id": "<evaluated id>",
  "run_id": "<trajectory run directory>",
  "base_task_family": "<lineage root>",
  "agent_id": "kimi_native",
  "model_id": "<model/version when known>",
  "environment_id": "<image/snapshot version when known>",
  "evaluator_version": "<hash/version when known>",
  "profile_source": "native|legacy_mapped|planner_backfill",
  "software": "libreoffice_writer",
  "feature_area": "Paragraph_Formatting/Alignment",
  "primary_dimension": "precision_control",
  "dimension_scores": {},
  "factors": {},
  "score": 1.0,
  "outcome_class": "pass|partial|fail|censored|confounded|invalid",
  "n_steps": 23,
  "max_steps": 50,
  "confounds": {},
  "validity": {"setup": "valid|unknown|invalid", "evaluator": "valid|unknown|invalid"},
  "action_profile": {
    "schema_version": "diagnostic_action_profile.v1",
    "measurement_scope": "required_exposure",
    "required_action_families": []
  },
  "action_observation": {
    "schema_version": "diagnostic_action_observation.v1",
    "measurement_scope": "observed_trace",
    "observed_action_counts": {},
    "observed_action_trace": [],
    "family_outcomes": {}
  },
  "software_profile": {},
  "feature_profile": {},
  "failure_mode": null
}
```

Use `pass_threshold` and `fail_threshold` for the outer classes. Scores between them are `partial`; do not collapse partial credit to pass or fail.

### Step 2: Build the Ability Map

Aggregate five views:

1. Capability view: success rate by dimension and intensity.
2. Software view: success rate by software.
3. Feature view: success rate by software feature taxonomy leaf.
4. Cross view: success rate by `(software, feature, capability, intensity)`.
5. Action view: exposure and outcome by action family such as click, type, shortcut, menu navigation, dialog entry, drag, scroll, and numeric-widget manipulation.

Read native v3 `software_profile`, `feature_profile`, and `action_profile`
directly. For older profiles, normalize aliases before aggregation. Software and
feature views aggregate valid rollout outcomes by exposure. Action views must
separate required exposure from observed action evidence.

For pyautogui-based OSWorld trajectories, run
`scripts/summarize_actions.py <traj.json>` to produce canonical observed-action
evidence. Keep the three action layers distinct:

- `required_exposure`: action families demanded by the evolved task profile.
- `observed_trace`: action families actually present in the rollout trajectory.
- `family_outcomes`: localized success or failure supported by checkpoints or
  unambiguous trace evidence.

Do not infer action-family ability from the final task score alone. A failed task
can contain successful action primitives, and a passed task does not prove that
every listed action family was exercised.

The final `capability_report.md` must contain these sections even when a section
has insufficient evidence:

1. Evidence validity and coverage, separating evolved proposals, evaluator-ready
   tasks, valid rollouts, censored runs, rejected sources, and failed jobs.
2. Capability boundaries by dimension and intensity, with episode and independent
   task-family counts.
3. Software-level results and uncertainty.
4. Feature-level results using realized taxonomy categories, not dispatch hints.
5. Action-level required exposure, observed exposure, and localized family outcomes.
6. Cross-cell findings for software, feature, capability, and intensity.
7. Known confounds, unsupported claims, and next-round diagnostic priorities.

Use only tasks where the dimension is primary (or an explicitly dispatched interaction) for clean boundary estimation. Non-primary scores are descriptive supporting evidence, not causal evidence for that dimension. Report pass, partial, fail, censored, and confounded counts separately.

For each capability, estimate boundary:

```text
stable_range: highest intensity with >=70% success and >=3 samples
failure_range: lowest intensity with <=40% success and >=3 samples
uncertain_range: intensity bins with 1-2 samples or mixed outcomes
```

When sample counts are small, say so. Do not overclaim a boundary from one task.

Also report consistency: no cell is `stable` or `failing` unless it has at least three clean observations from at least two distinct base task families. Report both episode count and independent-family count. A pass at a higher intensity and fail at a lower intensity is a monotonicity violation; flag it for matched replication instead of smoothing it away.

Only observations with valid setup and evaluator may enter clean boundaries. Profiles without an exact evaluated run count toward planned exposure coverage, not agent capability evidence. Multiple runs of one task are replicates; never keep only the best run.

### Step 3: Choose Batch Goals

Pick goals in this priority order:

1. Clean up confounded failures that block interpretation.
2. Refine uncertain boundaries near the pass/fail transition.
3. Test transfer of a suspected weakness across software/features.
4. Fill under-covered software/feature/capability cells.
5. Replicate surprising or non-monotonic results with matched probes.
6. Add small interaction probes only after relevant single dimensions are understood.

Use this default quota mix unless the user overrides it:

| Goal type | Target share |
|-----------|--------------|
| Boundary refinement | 40% |
| Cross-feature or cross-software transfer | 20% |
| Coverage expansion | 20% |
| Matched replication | 10% |
| Interaction probes | 10% |

After the first round, treat these shares as starting priors. Reallocate toward unresolved boundary mass, confounded cells, and missing matched controls instead of enforcing fixed quotas mechanically.

### Step 4: Select Diagnostic Cells

A diagnostic cell specifies what the task-level evolver should try to create:

```json
{
  "diagnostic_goal": "boundary_refinement",
  "primary_dimension": "precision_control",
  "target_intensity": 4,
  "secondary_dimensions": [],
  "software": "libreoffice_calc",
  "feature_area": "Formula/CellReferences",
  "control_dimensions": {
    "scale_consistency": {"max_intensity": 1},
    "target_grounding": {"max_intensity": 2}
  },
  "confound_limits": {
    "step_budget_pressure": "medium",
    "context_load": "medium",
    "verifier_risk": "low"
  },
  "rationale": "Prior Calc precision tasks pass at intensity 3 but fail at 5; test intensity 4 with low scale."
}
```

Prefer cells that isolate one primary dimension. Allow one secondary dimension only when it is natural and explicitly useful.

Use adaptive bracketing rather than always increasing difficulty:

- pass with no higher probe: raise the primary intensity by one;
- fail with no lower clean probe: lower it by one or remove the dominant confound;
- adjacent pass/fail: replicate both boundary cells or probe the missing midpoint;
- partial: keep intensity fixed and simplify one confound;
- censored: reduce target count or procedure length while preserving the intended factor;
- non-monotonic result: issue a matched replication before expanding coverage.

Encode the choice as `probe_direction`: use `upward` only from a clean pass, `downward` from a clean fail, `deconfound` from censored/confounded evidence, `transfer` at an already calibrated intensity, `replicate` for reliability/non-monotonicity, and `interaction` only after both component dimensions have at least one clean bracket. Prefer branching from the nearest clean ancestor over continuing from the latest failed child.

### Step 5: Match Cells to Source Tasks

For each candidate source task, estimate local affordances:

- Which capabilities this task can naturally raise.
- Which software feature leaf it already touches.
- Whether the artifact/setup supports the target cell.
- Whether the verifier can be written precisely.
- Whether step and context budget will confound interpretation.

Use hybrid selection:

```text
final_score =
  0.45 * diagnostic_value
+ 0.30 * local_fit
+ 0.15 * feasibility
+ 0.10 * coverage_value
```

Definitions:

- `diagnostic_value`: serves this round's boundary/transfer/coverage goal.
- `local_fit`: the source task naturally supports the requested evolution without unnatural bolt-ons.
- `feasibility`: completable under benchmark VM, setup, max-step, and verifier constraints.
- `coverage_value`: improves software/feature/capability coverage.

This is not pure batch control and not local greedy. The batch planner defines useful experiments; the source task must still be a good local fit.

Assign jobs sequentially, not as independent top-k rows. After each assignment,
recompute marginal diagnostic value and penalize redundant
software/feature/base-family cells. Every candidate must still receive exactly
one locally appropriate evolution job: reserve the highest-value candidates for
the batch's priority diagnostic cells, then assign the remaining candidates to
their best local boundary, transfer, coverage, or replication direction. Do not
force a task toward a dimension that is a poor local fit merely to satisfy a
quota. Record `cell_id`, optional `pair_id`, `candidate_rank`, and
`fallback_source_ids` where useful.

### Step 6: Write Dispatch Rows

Write `dispatch.jsonl`, one row per task-level job:

```json
{
  "round": "r2",
  "job_id": "r2-0007",
  "source_task_id": "<task id>",
  "task_path": "<path in traj_dir>",
  "software": "libreoffice_writer",
  "feature_area": "Paragraph_Formatting/Alignment",
  "diagnostic_goal": "boundary_refinement",
  "probe_direction": "upward|downward|deconfound|transfer|replicate|interaction",
  "primary_dimension": "precision_control",
  "target_intensity": 4,
  "secondary_dimensions": [],
  "control_dimensions": {
    "scale_consistency": {"max_intensity": 1},
    "target_grounding": {"max_intensity": 2}
  },
  "confound_limits": {
    "step_budget_pressure": "medium",
    "context_load": "medium",
    "verifier_risk": "low"
  },
  "selection_scores": {
    "diagnostic_value": 5,
    "local_fit": 4,
    "feasibility": 4,
    "coverage_value": 3,
    "final_score": 4.35
  },
  "rationale": "<why this task was assigned to this diagnostic cell>"
}
```

Dispatch only unique `source_task_id` values because one source and round map to one output directory. The runner will reject duplicates and ids outside `candidate_manifest`.

For the standard workflow, `dispatch.jsonl` must contain exactly one row for
every candidate in `candidate_manifest`. A per-invocation worker limit such as
`--n 5` is applied only after dispatch generation and after completed rows are
removed. It must never shrink the persisted dispatch queue. This allows the
batch analysis and full queue to be reused while task workers consume pending
rows in multiple invocations.

### Step 7: Write the Report

`capability_report.md` must include:

- Executive summary: strongest and weakest observed abilities.
- Capability table: success rate by dimension and intensity.
- Boundary estimates: stable, uncertain, failing ranges.
- Software table: success by software.
- Feature table: highest-risk feature areas.
- Action table: action-family exposure and evidence-backed outcome; do not claim an action boundary from final-state score alone.
- Cross findings: examples like "precision is good in Calc formulas but weak in Writer layout".
- Confounded findings: failures that need cleaner probes.
- Next-round plan: diagnostic goals and dispatch summary.

Separate three coverage levels for each software/feature/action cell: `exposed`, `validly_evaluated`, and `boundary_bracketed`. A complete report includes unknown, insufficient, censored, confounded, and infeasible cells; it is not merely a strongest-to-weakest ranking.

Keep claims calibrated to sample size. Use "suggests" for weak evidence and "observed boundary" only when there are enough samples.

## Dispatch Discipline

The planner should not write evolved tasks. It only writes plans and dispatch rows.

The task-level evolver should not redesign the whole batch. It can reject a dispatch row if local evidence shows infeasibility, but it must write a rejection record with the reason so the batch report can learn from it.
