"""Strict structural and semantic validation for evolved benchmark artifacts."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from . import capability_schema
from .coverage import cell_key
from .semantic_gate import SemanticGateResult, compare_semantics


POLICY_VERSION = "benchmark-objectives-v3"
MODES = {"difficulty", "coverage", "transfer_and_escalation", "combined"}
REQUIRED_OUTPUTS = (
    "evolved_task.json",
    "capability_profile.json",
    "cohort_analysis.json",
    "analysis.md",
    "task_card.json",
)


@dataclass
class ValidationResult:
    passed: bool
    errors: list[str]
    warnings: list[str]
    semantic_gate: dict[str, Any] | None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _load_outputs(root: Path) -> tuple[dict[str, dict[str, Any]], list[str]]:
    errors: list[str] = []
    values: dict[str, dict[str, Any]] = {}
    for name in REQUIRED_OUTPUTS:
        path = root / name
        if not path.is_file():
            errors.append(f"missing:{name}")
            continue
        if not name.endswith(".json"):
            if not path.read_text().strip():
                errors.append(f"empty:{name}")
            continue
        try:
            value = json.loads(path.read_text())
        except json.JSONDecodeError as exc:
            errors.append(f"invalid_json:{name}:{exc.lineno}")
            continue
        if not isinstance(value, dict):
            errors.append(f"not_object:{name}")
            continue
        values[name] = value
    return values, errors


def _profile_errors(profile: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    if profile.get("schema_version") != "benchmark_capability_profile.v2":
        errors.append("capability_profile:invalid schema_version")
    if profile.get("rubric_version") != "capability-rubric.v1":
        errors.append("capability_profile:invalid rubric_version")
    if (profile.get("provenance") or {}).get("pipeline") != "benchmark_evolution":
        errors.append("capability_profile:invalid provenance.pipeline")
    values: dict[str, dict[str, int]] = {}
    dimensions = set(capability_schema.DIMENSIONS)
    for field in ("source_scores", "evolved_scores", "deltas"):
        row = profile.get(field)
        if not isinstance(row, dict) or set(row) != dimensions:
            errors.append(f"capability_profile:{field} must contain exactly seven dimensions")
            continue
        values[field] = row
        for dimension, score in row.items():
            low, high = (-5, 5) if field == "deltas" else (0, 5)
            if not isinstance(score, int) or isinstance(score, bool) or not low <= score <= high:
                errors.append(f"capability_profile:{field}.{dimension} outside {low}..{high}")
    if len(values) == 3:
        expected = {
            dimension: values["evolved_scores"][dimension] - values["source_scores"][dimension]
            for dimension in capability_schema.DIMENSIONS
        }
        if values["deltas"] != expected:
            errors.append("capability_profile:deltas disagree with scores")
    errors.extend(
        f"capability_profile:{message}"
        for message in capability_schema.validate_scoring_evidence(
            profile.get("scoring_evidence"), require_complete=True
        )
    )
    errors.extend(
        f"capability_profile:hard_anchor:{message}"
        for message in capability_schema.hard_anchor_errors(profile)
    )
    return errors


def _coverage(evolved: dict[str, Any]) -> tuple[list[Any], list[Any]]:
    feature = list((evolved.get("taxonomy_coverage") or {}).get("coverage_delta") or [])
    capability = list((evolved.get("capability_coverage") or {}).get("coverage_delta") or [])
    return feature, capability


def _gate_errors(
    evolved: dict[str, Any], profile: dict[str, Any], cohort: dict[str, Any], card: dict[str, Any]
) -> list[str]:
    errors: list[str] = []
    design = evolved.get("cohort_design") or {}
    gate = evolved.get("benchmark_gate") or {}
    if evolved.get("source") != "benchmark_evolution":
        errors.append("evolved_task:source must be benchmark_evolution")
    if (evolved.get("evaluator") or {}).get("status") != "proposal_pending_verifier":
        errors.append("evolved_task:evaluator.status must be proposal_pending_verifier")
    if design.get("schema_version") != "benchmark_evolution_design.v2":
        errors.append("evolved_task:invalid cohort design schema")
    if design.get("evidence_policy_version") != POLICY_VERSION:
        errors.append("evolved_task:invalid evidence policy")
    eligibility = cohort.get("eligibility") or {}
    if eligibility.get("policy_version") != POLICY_VERSION or eligibility.get("eligible") is not True:
        errors.append("cohort_analysis:task is not eligible under current policy")
    if not cohort.get("clean_agents"):
        errors.append("cohort_analysis:no clean agents")
    if gate.get("schema_version") != "benchmark_growth_gate.v2":
        errors.append("benchmark_gate:invalid schema")
    if gate.get("policy_version") != POLICY_VERSION:
        errors.append("benchmark_gate:invalid policy")

    mode = str(gate.get("growth_mode") or "")
    selected = str((evolved.get("selected_candidate") or {}).get("candidate_type") or "")
    card_selected = str(card.get("selected_candidate_type") or "")
    design_selected = str(design.get("selected_growth_mode") or "")
    if mode not in MODES or len({mode, selected, card_selected, design_selected}) != 1:
        errors.append("growth mode disagrees across artifacts")
    anchor = gate.get("lineage_anchor") or {}
    if anchor.get("preserved") is not True or not anchor.get("source_core") or not anchor.get("evolved_expression"):
        errors.append("benchmark_gate:invalid lineage anchor")
    if gate.get("difficulty_non_regression") is not True:
        errors.append("benchmark_gate:self-declared non-regression is false")
    difficulty = gate.get("difficulty_growth") is True
    coverage_growth = gate.get("coverage_growth") is True
    movement = gate.get("difficulty_net_movement")
    if not difficulty and not coverage_growth:
        errors.append("benchmark_gate:no growth objective")
    if mode in {"difficulty", "combined", "transfer_and_escalation"}:
        if not difficulty or not isinstance(movement, (int, float)) or movement <= 0:
            errors.append("benchmark_gate:difficulty mode requires positive movement")

    deltas = profile.get("deltas") or {}
    positive = sorted(key for key, value in deltas.items() if isinstance(value, int) and value > 0)
    negative = sorted(key for key, value in deltas.items() if isinstance(value, int) and value < 0)
    if difficulty and not positive:
        errors.append("benchmark_gate:difficulty claim has no positive capability delta")
    if sorted(gate.get("positive_capability_deltas") or []) != positive:
        errors.append("benchmark_gate:positive delta list mismatch")
    if sorted(gate.get("negative_capability_deltas") or []) != negative:
        errors.append("benchmark_gate:negative delta list mismatch")
    tradeoffs = {
        row.get("dimension")
        for row in gate.get("accepted_tradeoffs") or []
        if isinstance(row, dict) and str(row.get("rationale") or "").strip()
    }
    if any(dimension not in tradeoffs for dimension in negative):
        errors.append("benchmark_gate:negative deltas lack tradeoffs")

    feature, capability = _coverage(evolved)
    if card.get("coverage_delta", []) != feature:
        errors.append("feature coverage delta mismatch")
    if card.get("capability_coverage_delta", []) != capability:
        errors.append("capability coverage delta mismatch")
    if gate.get("taxonomy_coverage_delta_count") != len(feature):
        errors.append("benchmark_gate:feature coverage count mismatch")
    if gate.get("capability_coverage_delta_count") != len(capability):
        errors.append("benchmark_gate:capability coverage count mismatch")
    errors.extend(
        capability_schema.validate_capability_delta_rows(
            capability, prefix="capability_coverage.coverage_delta"
        )
    )
    if coverage_growth and not feature and not capability:
        errors.append("benchmark_gate:coverage claim has no exact delta")
    claim = gate.get("coverage_registry_claim")
    if coverage_growth:
        if not isinstance(claim, dict):
            errors.append("benchmark_gate:coverage growth lacks registry claim")
        else:
            try:
                expected = cell_key(claim.get("surface"), claim.get("cell") or {})
            except ValueError as exc:
                errors.append(f"benchmark_gate:invalid registry claim:{exc}")
            else:
                if claim.get("cell_key") != expected or not claim.get("claim_id"):
                    errors.append("benchmark_gate:registry claim key/id mismatch")
    elif claim:
        errors.append("benchmark_gate:difficulty-only task retains coverage claim")
    if card.get("benchmark_gate") != gate:
        errors.append("task_card:benchmark gate mismatch")
    return errors


def validate_output(
    output_dir: str | Path,
    *,
    source_task: dict[str, Any] | None = None,
    strict_semantics: bool = True,
) -> ValidationResult:
    root = Path(output_dir)
    values, errors = _load_outputs(root)
    warnings: list[str] = []
    if errors:
        return ValidationResult(False, errors, warnings, None)
    evolved = values["evolved_task.json"]
    profile = values["capability_profile.json"]
    cohort = values["cohort_analysis.json"]
    card = values["task_card.json"]
    if not str(evolved.get("instruction") or "").strip():
        errors.append("evolved_task:missing instruction")
    errors.extend(_profile_errors(profile))
    errors.extend(_gate_errors(evolved, profile, cohort, card))

    semantic: SemanticGateResult | None = None
    if source_task is not None:
        semantic = compare_semantics(source_task, evolved)
        if not semantic.passed:
            errors.extend(f"semantic_gate:{message}" for message in semantic.errors)
    elif strict_semantics:
        errors.append("semantic_gate:source task is required for strict validation")
    else:
        warnings.append("semantic gate skipped because no source task was provided")
    return ValidationResult(
        passed=not errors,
        errors=errors,
        warnings=warnings,
        semantic_gate=semantic.to_dict() if semantic else None,
    )
