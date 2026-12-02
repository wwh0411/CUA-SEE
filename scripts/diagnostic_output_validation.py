#!/usr/bin/env python3
"""Deterministic validation for diagnostic task-evolution artifacts."""

from __future__ import annotations

import json
from pathlib import Path


DIMENSIONS = {
    "scale_consistency",
    "precision_control",
    "target_grounding",
    "state_dependent_reasoning",
    "procedure_following",
    "feature_integration",
    "verification_and_control",
}
CANONICAL_ACTIONS = {
    "click",
    "type",
    "shortcut",
    "menu_navigation",
    "dialog_entry",
    "drag",
    "scroll",
    "numeric_widget",
}
PROFILE_CARD_FIELDS = (
    "software",
    "feature_area",
    "software_profile",
    "feature_profile",
    "primary_dimension",
    "target_intensity",
    "realized_intensity",
    "dimension_scores",
    "validity",
    "action_profile",
    "evidence_quality",
)


def _read_json(path: Path, errors: list[str]) -> dict:
    if not path.is_file():
        errors.append(f"missing {path.name}")
        return {}
    try:
        value = json.loads(path.read_text())
    except Exception as exc:
        errors.append(f"invalid JSON in {path.name}: {exc}")
        return {}
    if not isinstance(value, dict):
        errors.append(f"{path.name} must contain a JSON object")
        return {}
    return value


def validate_rejected_output(out_dir: Path) -> list[str]:
    errors: list[str] = []
    rejected = _read_json(out_dir / "rejected_task.json", errors)
    if not rejected:
        return errors
    if rejected.get("schema_version") != "diagnostic_task_rejection.v1":
        errors.append("rejected_task schema_version must be diagnostic_task_rejection.v1")
    for key in ("source_task_id", "evol_id", "rejection_class", "reason", "validity"):
        if key not in rejected:
            errors.append(f"rejected_task missing {key}")
    dispatch_row = rejected.get("dispatch_row") or {}
    if dispatch_row.get("source_validity") == "infeasible":
        errors.append("infeasible source lineage must use feasibility_repair, not rejection")
    if any((out_dir / name).exists() for name in ("evolved_task.json", "capability_profile.json")):
        errors.append("rejected output must not coexist with evolved artifacts")
    return errors


def validate_evolved_output(out_dir: Path) -> list[str]:
    errors: list[str] = []
    task = _read_json(out_dir / "evolved_task.json", errors)
    profile = _read_json(out_dir / "capability_profile.json", errors)
    card = _read_json(out_dir / "task_card.json", errors)
    analysis_path = out_dir / "analysis.md"
    if not analysis_path.is_file() or not analysis_path.read_text().strip():
        errors.append("missing or empty analysis.md")
    if errors:
        return errors

    if profile.get("schema_version") != "diagnostic_capability_profile.v3":
        errors.append("capability_profile schema_version must be diagnostic_capability_profile.v3")
    if card.get("schema_version") != "diagnostic_task_card.v2":
        errors.append("task_card schema_version must be diagnostic_task_card.v2")
    for key in (
        "evol_id",
        "software",
        "feature_area",
        "software_profile",
        "feature_profile",
        "primary_dimension",
        "target_intensity",
        "realized_intensity",
        "dimension_scores",
        "factors",
        "confounds",
        "validity",
        "action_profile",
        "evidence_quality",
        "provenance",
        "diagnostic_interpretation",
    ):
        if key not in profile:
            errors.append(f"capability_profile missing {key}")

    scores = profile.get("dimension_scores") or {}
    if set(scores) != DIMENSIONS:
        errors.append("dimension_scores must contain exactly the seven canonical dimensions")
    for dimension, value in scores.items():
        if dimension in DIMENSIONS and (not isinstance(value, int) or not 0 <= value <= 5):
            errors.append(f"dimension_scores.{dimension} must be an integer from 0 to 5")

    secondary = profile.get("secondary_dimensions") or []
    if len(secondary) > 1 and profile.get("probe_direction") != "interaction":
        errors.append("at most one secondary dimension is allowed outside interaction probes")

    software_profile = profile.get("software_profile") or {}
    for key in ("software_id", "snapshot", "related_apps", "app_count", "cross_app", "source_task_validity"):
        if key not in software_profile:
            errors.append(f"software_profile missing {key}")
    if software_profile.get("source_task_validity") == "infeasible":
        design = task.get("diagnostic_design") or {}
        validity = profile.get("validity") or {}
        if design.get("evolution_mode") != "feasibility_repair":
            errors.append("infeasible source requires diagnostic_design.evolution_mode=feasibility_repair")
        if validity.get("evolved_task_status") != "feasible":
            errors.append("feasibility repair requires validity.evolved_task_status=feasible")
        if validity.get("source_task_status") != "infeasible":
            errors.append("feasibility repair must preserve validity.source_task_status=infeasible")

    feature_profile = profile.get("feature_profile") or {}
    for key in ("taxonomy_status", "dispatch_feature_area", "primary_feature", "required_features", "feature_count", "cross_feature"):
        if key not in feature_profile:
            errors.append(f"feature_profile missing {key}")

    action_profile = profile.get("action_profile") or {}
    if action_profile.get("schema_version") != "diagnostic_action_profile.v1":
        errors.append("action_profile schema_version must be diagnostic_action_profile.v1")
    if action_profile.get("measurement_scope") != "required_exposure":
        errors.append("action_profile measurement_scope must be required_exposure")
    actions = action_profile.get("required_action_families") or []
    unknown_actions = sorted(set(actions) - CANONICAL_ACTIONS)
    if unknown_actions:
        errors.append(f"noncanonical action families: {unknown_actions}")
    if len(actions) != len(set(actions)):
        errors.append("required_action_families contains duplicates")

    if profile.get("evidence_quality") not in {"high", "medium", "low"}:
        errors.append("evidence_quality must be high, medium, or low")
    validity = profile.get("validity") or {}
    for key in (
        "source_task_status",
        "evolved_task_status",
        "setup_status",
        "evaluator_status",
        "artifact_status",
    ):
        if key not in validity:
            errors.append(f"validity missing {key}")

    if task.get("id") != profile.get("evol_id"):
        errors.append("evolved_task.id does not match capability_profile.evol_id")
    if task.get("capability_profile") != profile:
        errors.append("embedded capability_profile does not deep-equal standalone profile")
    evaluator = task.get("evaluator") or {}
    if not evaluator.get("status") or not isinstance(evaluator.get("requirements"), list):
        errors.append("evolved_task evaluator must contain status and requirements list")

    for key in PROFILE_CARD_FIELDS:
        if card.get(key) != profile.get(key):
            errors.append(f"task_card.{key} does not match capability_profile")
    selection_scores = (task.get("diagnostic_design") or {}).get("selection_scores") or {}
    if selection_scores.get("score_scale") != "0-5":
        errors.append("diagnostic_design.selection_scores.score_scale must be 0-5")
    for key, value in selection_scores.items():
        if key == "score_scale":
            continue
        if not isinstance(value, (int, float)) or not 0 <= value <= 5:
            errors.append(f"selection score {key} must be numeric on a 0-5 scale")
    return errors


def validate_output_dir(out_dir: Path) -> tuple[str, list[str]]:
    out_dir = Path(out_dir)
    if (out_dir / "rejected_task.json").exists():
        errors = validate_rejected_output(out_dir)
        return ("rejected" if not errors else "invalid_rejection", errors)
    errors = validate_evolved_output(out_dir)
    return ("evolved" if not errors else "invalid_evolved", errors)


def evolved_output_valid(out_dir: Path) -> bool:
    status, errors = validate_output_dir(out_dir)
    return status == "evolved" and not errors


def rejected_output_valid(out_dir: Path) -> bool:
    status, errors = validate_output_dir(out_dir)
    return status == "rejected" and not errors
