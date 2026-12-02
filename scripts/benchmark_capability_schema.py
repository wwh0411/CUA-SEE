#!/usr/bin/env python3
"""Canonical seven-dimension benchmark capability schema and validation."""

from __future__ import annotations

from typing import Any


DIMENSIONS = (
    "scale_consistency",
    "precision_control",
    "target_grounding",
    "state_dependent_reasoning",
    "procedure_following",
    "feature_integration",
    "verification_and_control",
)

SCORING_CONTRACT_VERSION = "benchmark_capability_scoring_evidence.v1"

FACTOR_FIELDS = {
    "scale_consistency": (
        "target_count",
        "distinct_value_count",
        "operation_homogeneity",
    ),
    "precision_control": (
        "value_count",
        "value_types",
        "tolerance",
        "unit_conversion",
        "format_strictness",
        "coupled_values",
    ),
    "target_grounding": (
        "candidate_count",
        "distractor_similarity",
        "selection_basis",
        "target_visibility",
        "semantic_depth",
    ),
    "state_dependent_reasoning": (
        "state_variables_read",
        "derivation_steps",
        "branch_count",
        "initial_state_dependency",
    ),
    "procedure_following": (
        "subgoal_count",
        "ordering_strictness",
        "dependency_chain_length",
        "irreversible_steps",
        "save_or_export_required",
    ),
    "feature_integration": (
        "feature_count",
        "feature_distance",
        "data_transfer_required",
        "cross_object_linkage",
    ),
    "verification_and_control": (
        "verification_scope",
        "correction_required",
        "invariant_count",
        "side_effect_sensitivity",
    ),
}

INTEGER_FACTOR_FIELDS = {
    "target_count",
    "distinct_value_count",
    "value_count",
    "candidate_count",
    "derivation_steps",
    "branch_count",
    "subgoal_count",
    "dependency_chain_length",
    "feature_count",
    "invariant_count",
}
BOOLEAN_FACTOR_FIELDS = {
    "unit_conversion",
    "coupled_values",
    "initial_state_dependency",
    "save_or_export_required",
    "data_transfer_required",
    "cross_object_linkage",
    "correction_required",
}
LIST_FACTOR_FIELDS = {
    "value_types",
    "state_variables_read",
    "irreversible_steps",
}


def factor_template(dimension: str) -> dict[str, Any]:
    """Return a type-correct empty template for one canonical dimension."""
    result: dict[str, Any] = {}
    for field in FACTOR_FIELDS[dimension]:
        if field in INTEGER_FACTOR_FIELDS:
            result[field] = 0
        elif field in BOOLEAN_FACTOR_FIELDS:
            result[field] = False
        elif field in LIST_FACTOR_FIELDS:
            result[field] = []
        else:
            result[field] = "none"
    return result


def scoring_contract() -> dict[str, Any]:
    """Return the exact machine-readable scoring-evidence contract."""
    return {
        "schema_version": SCORING_CONTRACT_VERSION,
        "factors": {
            side: {dimension: factor_template(dimension) for dimension in DIMENSIONS}
            for side in ("source", "evolved")
        },
        "evidence": {
            side: {
                dimension: [
                    {
                        "artifact": "instruction|config|evaluator|taxonomy|verifier",
                        "fact": "artifact-grounded fact",
                        "anchor_reason": "why the fact matches the selected 0-5 anchor",
                    }
                ]
                for dimension in DIMENSIONS
            }
            for side in ("source", "evolved")
        },
        "confounds": {
            side: {
                "navigation_hiddenness": "low|medium|high",
                "verifier_risk": "low|medium|high",
                "setup_dependency": "light|medium|heavy",
            }
            for side in ("source", "evolved")
        },
        "quality": {
            "source_confidence": "low|medium|high",
            "evolved_confidence": "low|medium|high",
            "legacy_scores_used": False,
            "warnings": [],
        },
    }


def _factor_value_errors(path: str, field: str, value: Any) -> list[str]:
    if field in INTEGER_FACTOR_FIELDS:
        if not isinstance(value, int) or isinstance(value, bool) or value < 0:
            return [f"{path}.{field} must be a non-negative integer"]
    elif field in BOOLEAN_FACTOR_FIELDS:
        if not isinstance(value, bool):
            return [f"{path}.{field} must be boolean"]
    elif field in LIST_FACTOR_FIELDS:
        if not isinstance(value, list):
            return [f"{path}.{field} must be a list"]
    elif not isinstance(value, str) or not value.strip():
        return [f"{path}.{field} must be a non-empty string"]
    return []


def validate_scoring_evidence(
    scoring: Any,
    *,
    prefix: str = "capability_profile.json:scoring_evidence",
    require_complete: bool = True,
) -> list[str]:
    """Validate raw factors, with full evidence checks for the current contract."""
    errors: list[str] = []
    if not isinstance(scoring, dict):
        return [f"{prefix} must be an object"]
    if require_complete and scoring.get("schema_version") != SCORING_CONTRACT_VERSION:
        errors.append(f"{prefix}.schema_version is invalid")

    factors = scoring.get("factors")
    evidence = scoring.get("evidence")
    for side in ("source", "evolved"):
        side_factors = factors.get(side) if isinstance(factors, dict) else None
        if not isinstance(side_factors, dict) or set(side_factors) != set(DIMENSIONS):
            errors.append(f"{prefix}.factors.{side} must contain exactly seven dimensions")
        else:
            for dimension, required in FACTOR_FIELDS.items():
                row = side_factors.get(dimension)
                path = f"{prefix}.factors.{side}.{dimension}"
                if not isinstance(row, dict):
                    errors.append(f"{path} must be an object, not a list or scalar")
                    continue
                if require_complete:
                    missing = [field for field in required if field not in row]
                    if missing:
                        errors.append(f"{path} missing fields: {', '.join(missing)}")
                        continue
                    for field in required:
                        errors.extend(_factor_value_errors(path, field, row[field]))

        if require_complete:
            side_evidence = evidence.get(side) if isinstance(evidence, dict) else None
            if not isinstance(side_evidence, dict) or set(side_evidence) != set(DIMENSIONS):
                errors.append(f"{prefix}.evidence.{side} must contain exactly seven dimensions")
            else:
                for dimension, rows in side_evidence.items():
                    path = f"{prefix}.evidence.{side}.{dimension}"
                    if not isinstance(rows, list) or not rows:
                        errors.append(f"{path} must be a non-empty list")
                        continue
                    for index, row in enumerate(rows):
                        if not isinstance(row, dict) or any(
                            not isinstance(row.get(key), str) or not row[key].strip()
                            for key in ("artifact", "fact", "anchor_reason")
                        ):
                            errors.append(
                                f"{path}[{index}] requires non-empty artifact, fact, and anchor_reason"
                            )

    if require_complete:
        confounds = scoring.get("confounds")
        for side in ("source", "evolved"):
            row = confounds.get(side) if isinstance(confounds, dict) else None
            if not isinstance(row, dict):
                errors.append(f"{prefix}.confounds.{side} must be an object")

        quality = scoring.get("quality")
        if not isinstance(quality, dict):
            errors.append(f"{prefix}.quality must be an object")
        else:
            if quality.get("legacy_scores_used") is not False:
                errors.append(f"{prefix}.quality.legacy_scores_used must be false")
            if not isinstance(quality.get("warnings"), list):
                errors.append(f"{prefix}.quality.warnings must be a list")
    return errors


def hard_anchor_errors(profile: dict[str, Any]) -> list[str]:
    """Reject only unambiguous contradictions with capability-rubric.v1."""
    errors: list[str] = []
    scoring = profile.get("scoring_evidence") or {}
    factors = scoring.get("factors") or {}
    for side in ("source", "evolved"):
        scores = profile.get(f"{side}_scores") or {}
        rows = factors.get(side) or {}
        if not isinstance(scores, dict) or not isinstance(rows, dict):
            continue

        def row(dimension: str) -> dict[str, Any]:
            value = rows.get(dimension)
            return value if isinstance(value, dict) else {}

        score = scores.get("scale_consistency")
        count = row("scale_consistency").get("target_count")
        if isinstance(score, int) and isinstance(count, int):
            if score == 0 and count > 1:
                errors.append(f"{side}.scale_consistency score 0 conflicts with target_count={count}")
            if score >= 1 and count < 2:
                errors.append(f"{side}.scale_consistency score {score} requires at least two targets")
            if score == 4 and count < 7:
                errors.append(f"{side}.scale_consistency score 4 requires at least seven manual targets")
            if score == 5 and count <= 12:
                errors.append(f"{side}.scale_consistency score 5 requires more than twelve manual targets")

        score = scores.get("target_grounding")
        count = row("target_grounding").get("candidate_count")
        if isinstance(score, int) and isinstance(count, int) and score >= 2 and count < 2:
            errors.append(f"{side}.target_grounding score {score} requires at least two candidates")

        score = scores.get("state_dependent_reasoning")
        state = row("state_dependent_reasoning")
        if isinstance(score, int) and score >= 1 and not (
            state.get("state_variables_read") or state.get("initial_state_dependency")
        ):
            errors.append(f"{side}.state_dependent_reasoning score {score} lacks an initial-state dependency")

        score = scores.get("procedure_following")
        procedure = row("procedure_following")
        if isinstance(score, int) and score >= 4 and not (
            isinstance(procedure.get("dependency_chain_length"), int)
            and procedure.get("dependency_chain_length", 0) >= 4
            or procedure.get("irreversible_steps")
            or procedure.get("save_or_export_required") is True
        ):
            errors.append(f"{side}.procedure_following score {score} lacks a score-4 anchor")

        score = scores.get("feature_integration")
        feature = row("feature_integration")
        if isinstance(score, int) and score >= 4 and feature.get("cross_object_linkage") is not True:
            errors.append(f"{side}.feature_integration score {score} requires cross-object linkage")

        score = scores.get("verification_and_control")
        verification = row("verification_and_control")
        if isinstance(score, int) and score >= 4 and verification.get("correction_required") is not True:
            errors.append(f"{side}.verification_and_control score {score} requires conditional correction")
    return errors


def validate_capability_delta_rows(
    rows: Any,
    *,
    prefix: str,
) -> list[str]:
    """Validate exact capability-intensity coverage delta rows."""
    if not isinstance(rows, list):
        return [f"{prefix} must be a list"]
    errors: list[str] = []
    for index, row in enumerate(rows):
        path = f"{prefix}[{index}]"
        if not isinstance(row, dict):
            errors.append(f"{path} must be an object")
            continue
        dimension = row.get("dimension")
        if dimension not in DIMENSIONS:
            errors.append(f"{path}.dimension is invalid")
        intensity = row.get("intensity")
        if not isinstance(intensity, int) or isinstance(intensity, bool) or not 1 <= intensity <= 5:
            errors.append(
                f"{path}.intensity must be an integer from 1 to 5; do not use source_intensity/evolved_intensity aliases"
            )
        if not isinstance(row.get("verifier_requirement"), str) or not row["verifier_requirement"].strip():
            errors.append(f"{path}.verifier_requirement must be non-empty")
    return errors
