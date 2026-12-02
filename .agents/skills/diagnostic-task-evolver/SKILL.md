---
name: diagnostic-task-evolver
description: "Evolve one OSWorld-style task according to a batch diagnostic dispatch row, producing an evolved task with capability-profile scoring, feature coverage, confound controls, and verifier-oriented notes. Use after diagnostic-batch-planner when running parallel per-task evolution jobs, or when the user wants one task evolved toward a specific capability boundary such as repetition, precision, target grounding, state-dependent reasoning, procedure following, feature integration, or verification control."
---

# Diagnostic Task Evolver

## Purpose

Use this skill for one source task at a time. It consumes a `dispatch.jsonl` row from `diagnostic-batch-planner`, reads the task's trajectory evidence, and creates one diagnostically useful evolved task.

The goal is not simply to make the task harder. The goal is to create a clean probe for one primary capability at a target intensity while controlling confounds enough that future pass/fail results are interpretable.

Keep this workflow isolated from legacy task evolution. Write every new task artifact, log, and profile under the standalone `evolve_diagnose/` root, never under `task_evolution/`.

## Inputs

- `dispatch_row` or `dispatch_file`: JSON object, or a path to one runner-resolved row from `evolve_diagnose/<round>/jobs/`.
- `traj_dir` or `task_path`: source trajectory path.
- `round`: inherited from dispatch row, e.g. `e5`.
- `max_steps`: benchmark step budget if known.
- `feature_taxonomy_dir`: default `.agents/skills/task-evolver/taxonomies`.
- `output_dir`: default `evolve_diagnose/<evol_id>/`.

If no dispatch row is provided, accept explicit equivalents: `source_task_id`, `primary_dimension`, `target_intensity`, `software`, and optional `feature_area`.

When `dispatch_file` is provided, read it first and treat it as authoritative. Do not scan for or substitute a different source task.

## Outputs

Write immediately for this one task:

- `evolved_task.json`: OSWorld-compatible task JSON.
- `capability_profile.json`: standalone diagnostic profile.
- `analysis.md`: evidence, candidate evolutions, scores, and selected design.
- `task_card.json`: compact metadata for batch aggregation.

If the source task is infeasible, still write the four normal evolved-task
artifacts. Use `diagnostic_goal: "feasibility_repair"` and create the nearest
feasible, verifiable task in the same software/task lineage.

Before producing any output, read `references/profile-schema.md`. It defines
the required capability, software, feature, action, validity, and consistency
fields.

## Capability Dimensions

Use the same seven primary dimensions as the batch planner:

1. `scale_consistency`: repeated or bulk operations across targets.
2. `precision_control`: exact values and strict formatting.
3. `target_grounding`: finding the correct object among candidates.
4. `state_dependent_reasoning`: reading current state and deriving actions.
5. `procedure_following`: ordered multi-step workflows.
6. `feature_integration`: combining multiple app feature areas.
7. `verification_and_control`: checking results and controlling side effects.

Every evolved task should have:

- exactly one `primary_dimension`;
- at most one `secondary_dimension`, unless the dispatch explicitly asks for an interaction probe;
- explicit `control_dimensions` showing which other dimensions were intentionally kept low.

## Intensity and Factors

Score all dimensions `0-5`, but use factors for attribution.

Before scoring any candidate, read `references/capability-rubric.md`. Apply its anchored scoring rules consistently. Scores describe task demand, not predicted agent success.

### `scale_consistency`

Raise through target count and repeated execution. Record:

- `target_count`
- `distinct_value_count`
- `operation_homogeneity`: `same_operation_same_value`, `same_operation_distinct_values`, or `mixed_operations`
- `estimated_min_steps`
- `max_steps`
- `step_budget_ratio`
- `context_load`

Avoid interpreting high-target failures as pure scale failures when `step_budget_pressure` or `context_load` is high.

Estimate `estimated_min_steps` from the UI operations required by this exact task, not from instruction length. Compute `step_budget_ratio = estimated_min_steps / max_steps` and use the rubric thresholds. If the ratio is `>0.85`, `scale_consistency` cannot be the clean primary probe without redesign.

### `precision_control`

Raise through exact values. Record:

- `value_count`
- `value_types`: e.g. `exact_text`, `number`, `unit`, `hex_color`, `formula`, `filename`, `date`, `format`
- `tolerance`: `exact`, `small_numeric_tolerance`, or `semantic`
- `unit_conversion`
- `format_strictness`
- `coupled_values`

### `target_grounding`

Raise through target identification. Record:

- `candidate_count`
- `distractor_similarity`: `none`, `low`, `medium`, `high`
- `selection_basis`: `position`, `visible_label`, `content`, `metadata`, `computed_property`
- `target_visibility`
- `semantic_depth`

### `state_dependent_reasoning`

Raise through dependence on current state. Record:

- `state_variables_read`
- `derivation_steps`
- `branch_count`
- `initial_state_dependency`

This replaces the vague "read before act" idea. Split it into what state must be read and what must be derived.

### `procedure_following`

Raise through ordered subgoals. Record:

- `subgoal_count`
- `ordering_strictness`
- `dependency_chain_length`
- `irreversible_steps`
- `save_or_export_required`

### `feature_integration`

Raise through cross-feature composition. Record:

- `feature_count`
- `feature_distance`: `near`, `medium`, `far`
- `data_transfer_required`
- `cross_object_linkage`

### `verification_and_control`

Raise through checking, correction, and invariants. Record:

- `verification_scope`
- `correction_required`
- `invariant_count`
- `side_effect_sensitivity`

## Confounds

Record confounds separately:

```json
{
  "step_budget_pressure": "low|medium|high|blocking",
  "context_load": "low|medium|high",
  "navigation_hiddenness": "low|medium|high",
  "verifier_risk": "low|medium|high",
  "setup_dependency": "none|light|heavy"
}
```

If a confound would exceed the dispatch limit, either redesign the candidate or reject the row.

## Workflow

### Step 1: Read Required Evidence

Read enough evidence to understand the source task and local affordances:

- `traj.json`: action sequence and agent reasoning.
- `checkpoints.jsonl`: best score, pass/fail messages, failure modes.
- snapshots and screenshots when available, especially for single-task deep analysis.
- canonical `source_task_path` from dispatch when present; read its instruction, snapshot, config, evaluator, and related apps.
- source instruction and related apps/software.

Record `evidence_quality` as `high`, `medium`, or `low`. Missing screenshots alone does not require rejection when trajectory, checkpoints, and state snapshots provide enough evidence, but it lowers evidence quality. Never claim a UI-navigation failure mode from text-only evidence.

Inspect the canonical source evaluator before evolving. If its evaluator
function is `infeasible`, or the source task is explicitly an impossible/auth/
DRM/external-resource request, do not treat the source score or trajectory as
software-feature ability evidence. Instead, perform a `feasibility_repair`:

- preserve the source task id as the lineage parent and keep the same primary
  software;
- identify the closest supported feature or user intent that can be completed
  entirely in the current environment;
- create a real state-changing task, never a meta-task that merely reports that
  the original request is impossible;
- replace external/auth/DRM setup with a deterministic local artifact when
  needed, and document the setup change;
- require a low-risk executable verifier design;
- record `software_profile.source_task_validity: "infeasible"`,
  `diagnostic_design.evolution_mode: "feasibility_repair"`, and
  `validity.evolved_task_status: "feasible"`.

The repaired descendant may contribute to ability analysis after verifier
evolution and a valid rollout. The original infeasible observation remains
excluded from all capability, software, feature, and action success rates.

If the source evidence is missing and the row cannot be interpreted, write `rejected_task.json`.

Preserve the canonical source task's `config` in the evolved task unless the evolved instruction genuinely needs an additional setup artifact. Do not replace working setup with TODO strings. Keep evaluator requirements in `verifier_notes`; a later verifier-evolution stage may implement them.

### Step 2: Identify Local Affordances

List which dimensions the source task naturally supports. Examples:

- Email composition naturally supports `scale_consistency`, `precision_control`, `target_grounding`, and `verification_and_control`.
- Spreadsheet formula tasks naturally support `precision_control`, `state_dependent_reasoning`, and `feature_integration`.
- Writer formatting tasks naturally support `precision_control`, `target_grounding`, `procedure_following`, and `verification_and_control`.

Do not force a diagnostic dimension onto a task when it would be unnatural or unverifiable.

### Step 3: Generate Candidate Evolutions

Generate 3-5 candidates:

- At least two should target the dispatch `primary_dimension`.
- One may be the locally best alternative if the source task clearly supports a better diagnostic direction.
- One may be a lower-intensity fallback if the requested target intensity would be confounded.

Each candidate must include:

```json
{
  "candidate_id": "C1",
  "instruction": "<evolved natural-language task>",
  "primary_dimension": "precision_control",
  "target_intensity": 4,
  "secondary_dimensions": [],
  "dimension_scores": {
    "scale_consistency": 1,
    "precision_control": 4,
    "target_grounding": 2,
    "state_dependent_reasoning": 0,
    "procedure_following": 2,
    "feature_integration": 1,
    "verification_and_control": 1
  },
  "factors": {"precision_control": {"value_count": 4, "value_types": ["hex_color", "unit"]}},
  "confounds": {"step_budget_pressure": "medium", "context_load": "low", "verifier_risk": "low"},
  "expected_failure_modes": ["wrong_value", "partial_value_applied"],
  "verifier_notes": "<what the evaluator must check>"
}
```

Use a local intensity neighborhood: generate the requested intensity, one cleaner/lower fallback, and when feasible one adjacent higher or alternate-factor probe. This makes local greedy selection compatible with the batch experiment instead of turning dispatch into a rigid instruction.

### Step 4: Score Candidates

Use hybrid scoring:

```text
final_score =
  0.35 * dispatch_alignment
+ 0.25 * local_fit
+ 0.20 * diagnostic_cleanliness
+ 0.15 * feasibility
+ 0.05 * coverage_value
```

Score every component and `final_score` on a 0-5 scale. Record
`score_scale: "0-5"`; never mix 0-1 and 0-5 scores across tasks.

Keep the selected candidate identifier separate from its numeric scores. Store
the string identifier at `diagnostic_design.selected_candidate_id`; never put
`candidate_id` or `selected_candidate_id` inside `selection_scores`.

Definitions:

- `dispatch_alignment`: matches batch target dimension, intensity, software, feature, and control limits.
- `local_fit`: natural evolution from this source task and observed trajectory.
- `diagnostic_cleanliness`: isolates the primary dimension and controls confounds.
- `feasibility`: completable and verifiable within VM and step budget.
- `coverage_value`: useful software/feature/capability coverage.

Prefer a slightly less difficult but cleaner candidate over a harder confounded one.

### Step 5: Select or Reject

Select the highest-scoring candidate unless:

- It violates a hard dispatch confound limit.
- The final state is not uniquely verifiable.
- The task requires internet/auth/premium features.
- The instruction is unnatural or depends on external knowledge.

If all candidates fail, generate a lower-intensity feasible fallback in the
same software and lineage. Reserve `rejected_task.json` for corrupt or missing
source records where neither the canonical task nor its software can be
identified; normal infeasibility is not grounds for dropping a lineage.

### Step 6: Write Capability Profile

Read and follow `references/profile-schema.md`. In addition to the capability
fields below, every native profile must include `software_profile`,
`feature_profile`, canonical `action_profile`, top-level `evidence_quality`, and
the expanded validity fields. Use schema
`diagnostic_capability_profile.v3`.

`capability_profile.json` must include:

```json
{
  "schema_version": "diagnostic_capability_profile.v3",
  "rubric_version": "capability-rubric.v1",
  "round": "e5",
  "job_id": "e5-0007",
  "source_task_id": "<source>",
  "evol_id": "<base-source>-e5",
  "base_task_family": "<base-source>",
  "software": "libreoffice_calc",
  "feature_area": "Formula/CellReferences",
  "diagnostic_goal": "boundary_refinement",
  "probe_direction": "upward",
  "primary_dimension": "precision_control",
  "target_intensity": 4,
  "realized_intensity": 4,
  "secondary_dimensions": [],
  "control_dimensions": {"scale_consistency": {"max_intensity": 1}},
  "source_dimension_scores": {},
  "dimension_scores": {
    "scale_consistency": 1,
    "precision_control": 4,
    "target_grounding": 2,
    "state_dependent_reasoning": 0,
    "procedure_following": 2,
    "feature_integration": 1,
    "verification_and_control": 1
  },
  "dimension_deltas": {},
  "factors": {
    "precision_control": {
      "value_count": 4,
      "value_types": ["number", "unit", "hex_color"],
      "tolerance": "exact",
      "unit_conversion": true,
      "format_strictness": "high",
      "coupled_values": false
    }
  },
  "confounds": {
    "step_budget_pressure": "medium",
    "context_load": "low",
    "navigation_hiddenness": "medium",
    "verifier_risk": "low",
    "setup_dependency": "light"
  },
  "control_compliance": true,
  "validity": {
    "source_task_status": "valid",
    "evolved_task_status": "feasible",
    "setup_status": "inherited_valid",
    "evaluator_status": "pending_evolution",
    "artifact_status": "proposal_ready_for_verifier"
  },
  "action_profile": {
    "schema_version": "diagnostic_action_profile.v1",
    "measurement_scope": "required_exposure",
    "required_action_families": ["click", "type", "menu_navigation", "dialog_entry"],
    "action_factors": {
      "menu_depth": 2,
      "numeric_widget_count": 2,
      "drag_required": false,
      "scroll_required": false
    }
  },
  "provenance": {"profile_source": "native", "source_schema": null, "warnings": []},
  "expected_failure_modes": ["wrong_value", "wrong_unit", "partial_value_applied"],
  "diagnostic_interpretation": "If this fails without step-limit, treat it as evidence around precision_control intensity 4 for this feature."
}
```

`diagnostic_interpretation` must state which outcomes are attributable and which are not. At minimum, step-limit termination, blocking confounds, setup failure, and verifier failure must be excluded from a clean primary-capability failure.

`action_profile` is a separate measurement surface, not an eighth capability dimension. Record required families such as `click`, `type`, `shortcut`, `menu_navigation`, `dialog_entry`, `drag`, `scroll`, and `numeric_widget`. Record target size, menu depth, drag distance, scroll distance, and coordinate precision when they matter. A later trajectory observation determines whether those actions succeeded; task design alone establishes exposure only.

Use only the canonical action names in `references/profile-schema.md`. Record
software and feature exposure separately; do not assign software, feature, or
action "ability scores" before a valid rollout exists.

### Step 7: Tag Feature Coverage

Use `.agents/skills/task-evolver/taxonomies/<software>.yaml` when present. Record feature coverage in both `evolved_task.json` and `task_card.json`:

```json
{
  "taxonomy_file": "libreoffice_calc.yaml",
  "covered": [
    {"category": "Formula/CellReferences", "operation": "<exact operation from taxonomy>"}
  ],
  "uncovered_ops": [],
  "n_categories": 1,
  "n_operations": 1
}
```

Do not fabricate taxonomy categories. If no taxonomy matches, set `taxonomy_coverage: null` and use `feature_area` from dispatch as a free-text hint.

### Step 8: Write Evolved Task JSON

Embed the capability profile:

```json
{
  "id": "<evol_id>",
  "snapshot": "<software>",
  "instruction": "<selected evolved instruction>",
  "source": "diagnostic_task_proposal",
  "related_apps": ["<software>"],
  "original_task": {
    "id": "<source_task_id>",
    "instruction": "<original instruction>",
    "score": 1.0,
    "n_steps": 6
  },
  "diagnostic_design": {
    "round": "e5",
    "job_id": "e5-0007",
    "diagnostic_goal": "boundary_refinement",
    "probe_direction": "upward",
    "primary_dimension": "precision_control",
    "target_intensity": 4,
    "selected_candidate_id": "C1",
    "selection_scores": {
      "score_scale": "0-5",
      "dispatch_alignment": 5.0,
      "local_fit": 4.5,
      "diagnostic_cleanliness": 4.5,
      "feasibility": 5.0,
      "coverage_value": 4.0,
      "final_score": 4.65
    }
  },
  "capability_profile": {},
  "taxonomy_coverage": {},
  "config": ["<copy valid source setup; add only required setup changes>"],
  "evaluator": {
    "status": "pending_evolution",
    "requirements": ["<one exact requirement per evolved subgoal>"]
  }
}
```

This skill produces a diagnostic task proposal. Do not label it evaluation-ready while evaluator status is pending. A verifier-evolution stage must turn every evaluator requirement into an executable check before the task can contribute to validated capability boundaries. Never use TODO strings or comment-only evaluator entries as if they were callable evaluators.

The embedded `capability_profile` must deep-equal the standalone profile. The
realized `feature_area` may refine an inaccurate dispatch hint; preserve the
original hint under `feature_profile.dispatch_feature_area`.

Before reporting completion, run the repository's
`diagnostic_output_validation.validate_output_dir` against `output_dir`. JSON
syntax validation alone is insufficient. Repair every reported schema error
and rerun the validator until it exits successfully.

### Step 9: Write Analysis

`analysis.md` should include:

- Source task and trajectory summary.
- Checkpoint evidence and observed failure/success pattern.
- Dispatch row and intended diagnostic cell.
- Local affordance analysis.
- Candidate table with scores and confounds.
- Selected evolved instruction.
- Capability profile summary.
- Verifier notes and expected failure modes.

`task_card.json` must use schema `diagnostic_task_card.v2` and be a compact,
deterministic aggregation record containing `schema_version`, `evol_id`,
`base_task_family`, `source_task_id`, `round`, `software`, `feature_area`,
`software_profile`, `feature_profile`, `diagnostic_goal`, `probe_direction`,
`primary_dimension`, target and realized intensity, all `dimension_scores`,
factors for the primary dimension, controls/compliance, confounds, validity,
canonical action profile, evidence quality, and output status.

## Design Rules

- Keep the primary dimension clear; do not add unrelated difficulty.
- Do not maximize target count if step budget or context load will dominate.
- Prefer exact, script-checkable final states.
- Use natural user goals, not artificial benchmark-only instructions.
- Keep software feature tags separate from capability dimensions.
- If the task is locally better suited to another dimension than the dispatch asks for, either choose the best aligned feasible candidate or reject with a recommendation for reassignment. Do not silently redesign the batch plan.
- Derive one output id per source and round by stripping a terminal `-eN` and appending the current `-eN`; never append chains such as `-e4-e5`.
- Do not raise target count merely to reach intensity 5. A cleaner intensity-3 or intensity-4 probe is more useful than a censored stress test.
