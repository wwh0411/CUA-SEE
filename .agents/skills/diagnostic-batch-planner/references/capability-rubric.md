# Capability Scoring Rubric

Use this rubric in both batch planning and per-task evolution. Scores are ordinal task-demand levels, not agent-performance scores.

## General Rules

- Score from the instruction plus required initial state and verifier, not from how well an agent is expected to perform.
- Choose the anchor that best matches the dominant burden; do not add factor scores.
- Assign 5 only when the capability dominates the task and step/context confounds remain controlled.
- Record raw factors even when they do not change the ordinal score.
- Treat software features separately. A feature name is not a capability.
- For boundary evidence, use the dimension only when it is primary or part of a declared interaction probe.

## Anchors

| Score | `scale_consistency` | `precision_control` |
|---|---|---|
| 0 | One target; no repeated demand | No exact value or strict format |
| 1 | Two targets handled by one obvious bulk action | One categorical/default-like requirement |
| 2 | Two or three manual targets with the same operation/value | One or two simple exact values |
| 3 | Four to six targets, or several targets with distinct values | Several exact values or strict text/format matching |
| 4 | Seven to twelve manual targets across containers/views | Coupled exact values, units/conversion, formulas, or strict multi-field formatting |
| 5 | More than twelve targets with budget ratio <=0.70 and manageable context | Many coupled heterogeneous values where exactness dominates the task |

| Score | `target_grounding` | `state_dependent_reasoning` |
|---|---|---|
| 0 | One explicitly named, visible target | Final state does not depend on reading initial state |
| 1 | Visible label with no meaningful distractor | Read one directly visible state value |
| 2 | Two to four distinguishable candidates | Read state and apply one direct condition or transformation |
| 3 | Several similar candidates selected by content/metadata | Derive an answer in one or two steps, or handle two branches |
| 4 | Many similar/partly hidden candidates selected by computed property | Combine multiple state variables or follow a multi-branch derivation |
| 5 | Multi-stage grounding across containers with strong distractors | Repeated state updates and derivations dominate the task |

| Score | `procedure_following` | `feature_integration` |
|---|---|---|
| 0 | One independent operation | One feature area |
| 1 | Two independent obvious operations | Two controls in the same tightly coupled feature |
| 2 | Three or four subgoals with weak ordering | Two adjacent feature areas |
| 3 | Four to six subgoals with dependencies | Three feature areas or explicit data transfer between two |
| 4 | Long strict dependency chain, irreversible step, or exact save/export stage | Distant feature areas with cross-object linkage |
| 5 | Procedure dominates the task, includes guarded checkpoints, and remains budget-feasible | Cross-app or multi-artifact integration dominates the task |

| Score | `verification_and_control` |
|---|---|
| 0 | No invariant, check, correction, or side-effect constraint |
| 1 | One obvious completion condition such as file existence |
| 2 | One explicit postcondition or preservation constraint |
| 3 | Several invariants or one inspect-and-correct decision |
| 4 | Conditional correction across several objects with side-effect control |
| 5 | Repeated verification/recovery is the dominant task burden |

## Confound Thresholds

Calculate `step_budget_ratio = estimated_min_steps / max_steps`:

- `low`: ratio <= 0.45
- `medium`: 0.45 < ratio <= 0.70
- `high`: 0.70 < ratio <= 0.85
- `blocking`: ratio > 0.85

Estimate minimum steps conservatively from UI action groups. Do not use the observed agent step count as the minimum.

Classify `context_load` from the largest applicable signal:

- `low`: <=250 estimated instruction tokens, <=6 targets, and <=8 atomic constraints
- `medium`: 251-500 tokens, 7-12 targets, or 9-16 atomic constraints
- `high`: >500 tokens, >12 targets, or >16 atomic constraints

`navigation_hiddenness` is a confound/context factor, not a primary capability. Record whether required paths are obvious, indirect, or dependent on hidden UI state.

`verifier_risk` is high when the requested final state cannot be uniquely observed, when a dynamic expected value is unavailable to the verifier, or when multiple materially different states would receive the same score.

## Outcome Classes

- `pass`: score >= `pass_threshold`, valid setup/verifier, and no blocking confound.
- `partial`: score lies strictly between fail and pass thresholds.
- `fail`: score <= `fail_threshold`, run is not step-limited, and no blocking confound exists.
- `censored`: run reaches max steps or context/output limits before a clean result.
- `confounded`: setup, navigation, budget, or verifier issues dominate attribution.
- `invalid`: missing/corrupt trajectory or evaluator result.

Keep raw score and checkpoint counts even when the outcome is censored or confounded.

## Legacy Profile Mapping

Normalize `capability_profile.v1` only for compatibility. Directly map only dimensions whose meanings are stable; treat the rest as hints and rescore from the instruction and raw factors.

| Legacy dimension | Diagnostic dimension |
|---|---|
| `repetition_scale` | `scale_consistency` |
| `value_precision` | `precision_control` |
| `target_disambiguation` | `target_grounding` |
| `cross_feature_integration` | `feature_integration` |
| `navigation_indirection` | confound `navigation_hiddenness`, not a capability score |

Rescore `read_before_act`, `state_dependency`, `operation_complexity`, `self_verification`, and `robustness_recovery` from the actual instruction. Their legacy meanings are too broad for a mechanical one-to-one conversion.

Mark mapped profiles `profile_source: "legacy_mapped"` and confidence `medium`. Mark profiles inferred from instruction `planner_backfill` and confidence `low`. Never present either as native calibrated evidence.
