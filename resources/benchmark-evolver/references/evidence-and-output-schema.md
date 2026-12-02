# Benchmark Evolution Evidence and Output Schemas

Use these schemas for benchmark evolution artifacts.

## 1. Cohort Manifest

```json
{
  "schema_version": "cohort_run_manifest.v1",
  "campaign_id": "benchmark-evolution-e2",
  "target_round": "e2",
  "expected_agents": ["kimi", "seed", "gemini"],
  "agents": [
    {
      "agent_id": "kimi",
      "model_id": "<exact model/version>",
      "trajectory_root": "/path/to/eval_agent/kimi/round1",
      "environment_id": "<image/version>",
      "evaluator_version": "<hash/version>",
      "max_steps": 50
    }
  ],
  "task_ids": ["<optional authoritative task pool>"],
  "coverage_report": "<optional path>",
  "previous_rounds": ["<optional path>"],
  "runner_metadata": {
    "evidence_policy_version": "benchmark-objectives-v3",
    "minimum_observed_agents": 1,
    "minimum_clean_agents": 1,
    "replicate_policy": "preserve_all",
    "output_root": "evolve_benchmark/e2",
    "coverage_registry": "evolve_benchmark/e2/coverage_registry.json",
    "coverage_dispatch_path": "evolve_benchmark/e2/_runs/<campaign>/coverage_dispatch.json"
  }
}
```

Keep agent identity explicit. Do not infer it from an unordered directory list.

## 2. Normalized Observation

Write one observation per retained run:

```json
{
  "schema_version": "cohort_observation.v1",
  "campaign_id": "<campaign>",
  "task_id": "<canonical source task id>",
  "base_task_family": "<lineage root>",
  "agent_id": "kimi",
  "model_id": "<version>",
  "run_id": "<stable id>",
  "trajectory_path": "<path>",
  "environment_id": "<version>",
  "evaluator_version": "<version>",
  "score": 1.0,
  "execution_valid": true,
  "clean": true,
  "quality_status": "clean|confounded|invalid",
  "quality_flags": [],
  "checkpoint_runtime_valid": true,
  "passed_count": 4,
  "total": 4,
  "outcome_class": "pass|partial|fail|censored|confounded|invalid",
  "n_steps": 12,
  "max_steps": 50,
  "termination": "finished|step_limit|error|unknown",
  "checkpoint_results": [],
  "first_pass_step": {},
  "regressed_checkpoints": [],
  "failure_modes": [],
  "path_signature": ["<semantic action family>"],
  "validity": {
    "setup": "valid|unknown|invalid",
    "evaluator": "valid|unknown|invalid",
    "comparison": "compatible|confounded"
  },
  "evidence_available": {
    "trajectory": true,
    "checkpoints": true,
    "snapshots": true,
    "screenshots": true
  }
}
```

`clean` describes evidence integrity, not success. A valid zero score is clean. A max-step run may be clean and censored. Preserve invalid and confounded replicates instead of silently dropping them.

## 3. Cohort Analysis

```json
{
  "schema_version": "cohort_task_analysis.v1",
  "campaign_id": "<campaign>",
  "source_task_id": "<task>",
  "expected_agents": ["kimi", "seed", "gemini"],
  "observed_agents": ["kimi", "seed", "gemini"],
  "clean_agents": ["kimi", "seed", "gemini"],
  "unclean_agents": [],
  "episode_count": 3,
  "clean_episode_count": 3,
  "eligibility": {
    "policy_version": "benchmark-objectives-v3",
    "minimum_clean_agents": 1,
    "clean_agent_count": 3,
    "eligible": true,
    "reason": "clean-agent threshold met"
  },
  "cohort_class": "universal_easy|mostly_mastered|single_clean_pass|discriminating|universal_hard|unstable|confounded",
  "outcome_counts": {
    "pass": 3,
    "partial": 0,
    "fail": 0,
    "censored": 0,
    "confounded": 0,
    "invalid": 0
  },
  "per_agent": {},
  "score_summary": {"median": 1.0, "min": 1.0, "max": 1.0},
  "step_summary": {"median": 8, "min": 6, "max": 11},
  "checkpoint_agreement": [],
  "common_mastered_subgoals": [],
  "shared_failure_modes": [],
  "cohort_disagreement": [],
  "agent_specific_findings": [],
  "successful_path_diversity": {},
  "confounds": [],
  "evidence_quality": "high|medium|low",
  "evidence_confidence": "high|medium|low",
  "allowed_growth": {
    "max_primary_capability_delta": 2,
    "max_added_feature_leaves": 1,
    "preferred_modes": ["difficulty", "coverage", "transfer_and_escalation", "combined"]
  }
}
```

Confidence controls escalation strength; it does not flatten performance disagreement or redefine evidence validity.

## 4. Candidate Record

```json
{
  "candidate_id": "C1",
  "candidate_type": "difficulty|coverage|transfer_and_escalation|combined",
  "growth_mode": "difficulty|coverage|transfer_and_escalation|combined",
  "mechanisms": ["B", "J"],
  "instruction": "<natural outcome-based instruction>",
  "lineage_anchor": {
    "source_core": "<core source goal or capability>",
    "evolved_expression": "<how the evolved task still measures it>",
    "preserved": true
  },
  "capability_deltas": {"precision_control": 1, "target_grounding": -1},
  "coverage_target": {
    "surface": "feature|capability",
    "cell": {
      "software": "libreoffice_calc",
      "category": "Formula/CellReferences",
      "operation": "<exact taxonomy operation>"
    },
    "assigned": true,
    "realized": true,
    "decline_reason": null
  },
  "difficulty_assessment": {
    "source_level": 2.5,
    "evolved_level": 3.0,
    "net_movement": 0.5,
    "difficulty_growth": true,
    "difficulty_non_regression": true,
    "positive_evidence": ["<measurable demand increase>"],
    "accepted_tradeoffs": [
      {
        "dimension": "target_grounding",
        "delta": -1,
        "rationale": "Replaced incidental navigation with stronger state dependency"
      }
    ]
  },
  "source_taxonomy_coverage": [],
  "evolved_taxonomy_coverage": [],
  "coverage_delta": [],
  "source_capability_coverage": [
    {"dimension": "precision_control", "intensity": 2}
  ],
  "evolved_capability_coverage": [
    {"dimension": "precision_control", "intensity": 3}
  ],
  "capability_coverage_delta": [
    {
      "dimension": "precision_control",
      "intensity": 3,
      "verifier_requirement": "Check all exact values and formatting"
    }
  ],
  "coverage_growth": false,
  "transfer_mapping": null,
  "estimated_min_steps": 18,
  "step_budget_ratio": 0.36,
  "evidence_support": {
    "structural": [],
    "cohort_consensus": [],
    "cohort_disagreement": [],
    "agent_specific": []
  },
  "single_agent_dependency": false,
  "expected_cohort_movement": "<qualitative expectation>",
  "verifier_requirements": [],
  "confounds": [],
  "scores": {
    "feasibility": 0,
    "verifiability": 0,
    "calibrated_difficulty": 0,
    "coverage_gain": 0,
    "model_neutrality": 0,
    "naturalness": 0,
    "final_score": 0
  },
  "status": "selected|rejected",
  "rejection_reasons": []
}
```

For `transfer_and_escalation`, replace `transfer_mapping` with:

```json
{
  "underlying_capability": "<what remains invariant>",
  "source_context": "<source instance/context>",
  "evolved_context": "<new instance/context>",
  "escalation": "<new measurable demand>",
  "escalation_capability_delta": {"state_dependency": 1}
}
```

Plain context substitution without an escalation is not selectable.

## 5. Capability Profile

Every new or rescored benchmark capability profile uses this canonical core:

```json
{
  "schema_version": "benchmark_capability_profile.v2",
  "provenance": {
    "pipeline": "benchmark_evolution",
    "profile_source": "native|legacy_rescored",
    "scoring_method": "instruction_config_verifier_rubric_anchor"
  },
  "rubric_version": "capability-rubric.v1",
  "source_scores": {
    "scale_consistency": 0,
    "precision_control": 0,
    "target_grounding": 0,
    "state_dependent_reasoning": 0,
    "procedure_following": 0,
    "feature_integration": 0,
    "verification_and_control": 0
  },
  "evolved_scores": {},
  "deltas": {},
  "scoring_evidence": {
    "schema_version": "benchmark_capability_scoring_evidence.v1",
    "factors": {"source": {}, "evolved": {}},
    "evidence": {"source": {}, "evolved": {}},
    "confounds": {"source": {}, "evolved": {}},
    "quality": {"legacy_scores_used": false, "warnings": []}
  },
  "legacy_scores": null
}
```

`source_scores`, `evolved_scores`, and `deltas` must contain exactly the seven canonical dimensions with integer scores from 0–5. Each delta must equal evolved minus source. For every side and dimension, record the raw rubric factors and at least one evidence item grounded in the instruction, config, evaluator requirement, taxonomy row, or executable verifier. Do not inflate counts from verifier checkpoint rows or automatically generated output cells. Historical ten-dimension values may be preserved under `legacy_scores`, but never mixed into canonical coverage cells.

The raw-factor contract is literal. Under both `scoring_evidence.factors.source` and `.evolved`, every dimension is an object containing all fields below. Do not replace an object with a prose array and do not rename fields.

| Dimension | Required typed fields |
|---|---|
| `scale_consistency` | `target_count:int>=0`, `distinct_value_count:int>=0`, `operation_homogeneity:str` |
| `precision_control` | `value_count:int>=0`, `value_types:list`, `tolerance:str`, `unit_conversion:bool`, `format_strictness:str`, `coupled_values:bool` |
| `target_grounding` | `candidate_count:int>=0`, `distractor_similarity:str`, `selection_basis:str`, `target_visibility:str`, `semantic_depth:str` |
| `state_dependent_reasoning` | `state_variables_read:list`, `derivation_steps:int>=0`, `branch_count:int>=0`, `initial_state_dependency:bool` |
| `procedure_following` | `subgoal_count:int>=0`, `ordering_strictness:str`, `dependency_chain_length:int>=0`, `irreversible_steps:list`, `save_or_export_required:bool` |
| `feature_integration` | `feature_count:int>=0`, `feature_distance:str`, `data_transfer_required:bool`, `cross_object_linkage:bool` |
| `verification_and_control` | `verification_scope:str`, `correction_required:bool`, `invariant_count:int>=0`, `side_effect_sensitivity:str` |

Each `scoring_evidence.evidence.<side>.<dimension>` value is a non-empty list of objects with non-empty `artifact`, `fact`, and `anchor_reason` strings. `scoring_evidence.confounds.source` and `.evolved` are objects. `quality.legacy_scores_used` is exactly `false` and `quality.warnings` is a list.

Capability-intensity coverage deltas use exactly this row shape in both `evolved_task.capability_coverage.coverage_delta` and `task_card.capability_coverage_delta`:

```json
{
  "dimension": "procedure_following",
  "intensity": 4,
  "verifier_requirement": "Check the ordered task obligations and final state"
}
```

`intensity` is the evolved score for that dimension and is an integer from 1–5. Do not substitute `source_intensity` or `evolved_intensity`. Copy the same selected mode into `evolved_task.selected_candidate.candidate_type`, `task_card.selected_candidate_type`, `benchmark_gate.growth_mode`, and `cohort_design.selected_growth_mode`.

## 6. Evolved Task

```json
{
  "id": "<evol_id>",
  "snapshot": "<software>",
  "instruction": "<evolved instruction>",
  "source": "benchmark_evolution",
  "related_apps": ["<software>"],
  "original_task": {
    "id": "<source_task_id>",
    "instruction": "<source instruction>",
    "cohort_outcomes": {"kimi": [], "seed": [], "gemini": []}
  },
  "cohort_design": {
    "schema_version": "benchmark_evolution_design.v2",
    "evidence_policy_version": "benchmark-objectives-v3",
    "campaign_id": "<campaign>",
    "round": "e2",
    "cohort_class": "universal_easy",
    "expected_agents": ["kimi", "seed", "gemini"],
    "selected_candidate_id": "C4",
    "selected_growth_mode": "combined",
    "single_agent_dependency": false,
    "generalization_rationale": "<why this is model-neutral>",
    "expected_cohort_movement": "<qualitative expectation>"
  },
  "benchmark_gate": {
    "schema_version": "benchmark_growth_gate.v2",
    "policy_version": "benchmark-objectives-v3",
    "growth_mode": "difficulty|coverage|transfer_and_escalation|combined",
    "lineage_anchor": {
      "source_core": "<core source goal or capability>",
      "evolved_expression": "<continued measurement in evolved task>",
      "preserved": true
    },
    "difficulty_growth": true,
    "difficulty_non_regression": true,
    "difficulty_net_movement": 0.5,
    "positive_capability_deltas": ["operation_complexity"],
    "negative_capability_deltas": ["target_grounding"],
    "accepted_tradeoffs": [
      {
        "dimension": "target_grounding",
        "delta": -1,
        "rationale": "Replaced incidental navigation with stronger state dependency"
      }
    ],
    "coverage_growth": true,
    "taxonomy_coverage_delta_count": 1,
    "capability_coverage_delta_count": 0,
    "transfer_mapping": null,
    "coverage_registry_claim": {
      "claim_id": "<atomic claim id>",
      "cell_key": "<canonical registry key>",
      "surface": "feature|capability",
      "cell": {}
    }
  },
  "evolution_analysis": {
    "why_source_is_ready": "<cohort-grounded reason>",
    "how_evolved_changes_measurement": "<difficulty and/or coverage contribution>",
    "how_lineage_is_preserved": "<core comparison anchor>",
    "new_operations_required": []
  },
  "capability_profile": {},
  "taxonomy_coverage": {
    "taxonomy_file": "<software>.yaml",
    "source_covered": [],
    "evolved_covered": [],
    "coverage_delta": [],
    "uncovered_ops": []
  },
  "capability_coverage": {
    "rubric_version": "capability-rubric.v1",
    "source_cells": [],
    "evolved_cells": [],
    "coverage_delta": []
  },
  "action_profile": {
    "schema_version": "diagnostic_action_profile.v1",
    "measurement_scope": "required_exposure",
    "required_action_families": [],
    "action_factors": {}
  },
  "config": [],
  "evaluator": {
    "status": "proposal_pending_verifier",
    "requirements": []
  }
}
```

Copy `benchmark_gate` identically into `task_card.json`. The gate is valid when the lineage anchor is preserved, difficulty does not materially regress, and either difficulty or coverage grows. `difficulty`, `combined`, and `transfer_and_escalation` require positive difficulty movement. `coverage` requires a non-empty exact feature-cell or capability-intensity-cell delta and permits stable difficulty.

## 7. Rejected Task

Use `rejected_task.json` only for evidence-integrity or feasibility failure:

```json
{
  "schema_version": "cohort_task_rejection.v2",
  "evidence_policy_version": "benchmark-objectives-v3",
  "source_task_id": "<task>",
  "evol_id": "<target id>",
  "rejection_class": "no_clean_evidence|corrupt_source|incompatible_lineage|infeasible_setup|unavailable_dependency|unverifiable_target|no_coherent_growth_candidate",
  "reason": "<evidence-backed explanation>",
  "expected_agents": [],
  "observed_agents": [],
  "clean_agents": [],
  "quality_flags_by_run": {},
  "validity": {
    "source": "valid|invalid|unknown",
    "setup": "valid|invalid|unknown",
    "evaluator": "valid|invalid|unknown"
  }
}
```

Do not reject merely because performance is low. Use structural evidence and conservative escalation when clean evidence exists.

## 8. Task Card

Write `task_card.json` as a deterministic aggregation record containing:

- schema, campaign, round, source id, evolved id, and lineage root;
- software and feature leaves;
- agent and episode evidence counts;
- cohort class, outcomes, evidence quality, and eligibility;
- selected candidate type, growth mode, and mechanisms;
- lineage anchor;
- source/evolved capability scores, deltas, difficulty assessment, and accepted tradeoffs;
- source/evolved feature coverage and capability-intensity coverage;
- assigned coverage target and realization status;
- auxiliary action exposure;
- the identical `benchmark_gate`;
- model-neutrality, validity, and output status.

Do not copy full reasoning, screenshots, or long checkpoint messages into the task card.

## 9. Round Summary

After batch selection, write round-level objective evidence into the runner summary:

```json
{
  "schema_version": "benchmark_round_objectives.v1",
  "policy_version": "benchmark-objectives-v3",
  "selected_task_count": 100,
  "difficulty_growth_task_count": 60,
  "coverage_growth_task_count": 55,
  "both_growth_task_count": 15,
  "aggregate_difficulty_movement": 42.5,
  "new_taxonomy_operations": [],
  "new_capability_intensity_cells": [],
  "difficulty_frontier_growth": true,
  "coverage_growth": true,
  "round_objectives_met": true
}
```

Count exact set additions rather than repeated mentions of the same operation or dimension.

## 10. Coverage Registry

Keep one `coverage_registry.json` in every round root. It uses
`benchmark_coverage_registry.v1`, inherits the previous round's
`committed_cells`, and stores current `active_claims`. Feature cells are keyed
by exact software, category, and operation; capability cells are keyed by one
of the seven diagnostic dimensions and an active intensity from 1–5.

Workers must claim a coverage cell through
`osgym-evolve coverage claim` and copy the returned claim object
into `benchmark_gate.coverage_registry_claim`. The claimed cell must appear in
the task's exact coverage delta. The runner commits the claim only after the
five task artifacts pass validation; otherwise it releases the claim. A
difficulty-only task has no registry claim.
