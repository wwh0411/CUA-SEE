#!/usr/bin/env python3
"""Analyze static feature and capability coverage of diagnostic evolved tasks.

This analyzer consumes ``diagnostic_capability_profile.v3`` task-demand
profiles.  It deliberately does not infer evaluated agent ability from those
profiles; agent ability requires valid rollout observations.

Typical usage::

    python3 scripts/analyze_diagnostic_coverage.py --agent kimi --round e1
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import re
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable


PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_ROOT = PROJECT_ROOT / "evolve_diagnose"
DEFAULT_TAXONOMY_DIR = PROJECT_ROOT / ".agents" / "skills" / "task-evolver" / "taxonomies"
DEFAULT_R0_FEATURE_MAP_NAME = "osworld_r0_feature_profiles.jsonl"

DIMENSIONS = (
    "scale_consistency",
    "precision_control",
    "target_grounding",
    "state_dependent_reasoning",
    "procedure_following",
    "feature_integration",
    "verification_and_control",
)
ACTION_FAMILIES = (
    "click",
    "type",
    "shortcut",
    "menu_navigation",
    "dialog_entry",
    "drag",
    "scroll",
    "numeric_widget",
)
ROUND_RE = re.compile(r"^e(\d+)$", re.IGNORECASE)
ROUND0_MAP_SCHEMA = "diagnostic_round0_feature_profile.v1"
ROUND0_MAP_STATUSES = {"mapped", "partial", "uncovered", "infeasible"}


def normalize_round(value: str) -> str:
    value = value.strip().lower()
    if value.isdigit():
        value = f"e{value}"
    match = ROUND_RE.fullmatch(value)
    if not match:
        raise argparse.ArgumentTypeError("round must look like e1 or 1")
    return f"e{int(match.group(1))}"


def round_number(value: str) -> int:
    match = ROUND_RE.fullmatch(value.lower())
    if not match:
        raise ValueError(f"invalid round: {value}")
    return int(match.group(1))


def pct(numerator: int | float, denominator: int | float) -> float | None:
    if not denominator:
        return None
    return round(100.0 * numerator / denominator, 2)


def mean(values: Iterable[float]) -> float | None:
    values = list(values)
    if not values:
        return None
    return round(sum(values) / len(values), 3)


def effective_number(counter: Counter[str]) -> float:
    """Return exp(Shannon entropy), a compact distribution-diversity metric."""
    total = sum(counter.values())
    if not total:
        return 0.0
    entropy = -sum((count / total) * math.log(count / total) for count in counter.values())
    return round(math.exp(entropy), 3)


def sorted_counter(counter: Counter[Any]) -> dict[str, int]:
    return {str(key): counter[key] for key in sorted(counter, key=str)}


def as_dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def jsonable_cells(cells: Iterable[tuple[Any, ...]]) -> list[list[Any]]:
    return [list(cell) for cell in sorted(cells, key=lambda item: tuple(map(str, item)))]


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


@dataclass
class ProfileRecord:
    path: Path
    data: dict[str, Any]
    round: str
    round_number: int
    evol_id: str
    base_task_family: str
    software: str
    features: set[tuple[str, str]] = field(default_factory=set)
    actions: set[str] = field(default_factory=set)


@dataclass
class LoadResult:
    records: list[ProfileRecord]
    issues: list[dict[str, str]]
    discovered_files: int


@dataclass
class Taxonomy:
    path: Path
    categories: set[str]
    operations: set[tuple[str, str]]


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument(
        "--agent",
        help="Agent/campaign directory under --root, for example kimi.",
    )
    source.add_argument(
        "--task-root",
        type=Path,
        help="Direct path containing <task-id>-eN/capability_profile.json.",
    )
    parser.add_argument("--round", required=True, type=normalize_round, help="Target round, e.g. e1.")
    parser.add_argument("--root", type=Path, default=DEFAULT_ROOT, help="Diagnostic evolution root.")
    parser.add_argument(
        "--taxonomy-dir",
        type=Path,
        default=DEFAULT_TAXONOMY_DIR,
        help="Directory containing one <software>.yaml taxonomy per application.",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        help="Output directory; defaults to <task-root>/<round>.",
    )
    parser.add_argument(
        "--round0-feature-map",
        type=Path,
        help=(
            "Round0 taxonomy sidecar JSONL; defaults to "
            "<diagnostic-root>/_source_taxonomy_profiles/osworld_r0_feature_profiles.jsonl."
        ),
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="Fail if a selected-round profile is malformed or missing core fields.",
    )
    return parser.parse_args(argv)


def profile_round(data: dict[str, Any], path: Path) -> str | None:
    name_match = re.search(r"-e(\d+)$", path.parent.name, re.IGNORECASE)
    directory_round = f"e{int(name_match.group(1))}" if name_match else None
    value = data.get("round")
    if isinstance(value, str):
        try:
            profile_value = normalize_round(value)
            return directory_round or profile_value
        except argparse.ArgumentTypeError:
            pass
    return directory_round


def canonical_software(data: dict[str, Any]) -> str | None:
    software_profile = as_dict(data.get("software_profile"))
    candidates = (data.get("software"), software_profile.get("software_id"))
    for candidate in candidates:
        if isinstance(candidate, str) and candidate.strip() and candidate != "base_setup":
            normalized = candidate.strip()
            return "vscode" if normalized == "code" else normalized
    related_apps = software_profile.get("related_apps") or []
    if len(related_apps) == 1 and isinstance(related_apps[0], str):
        return "vscode" if related_apps[0] == "code" else related_apps[0]
    return None


def feature_rows(data: dict[str, Any], profile_path: Path) -> list[dict[str, Any]]:
    feature_profile = as_dict(data.get("feature_profile"))
    features = feature_profile.get("required_features") or []
    if isinstance(features, list) and any(isinstance(item, dict) for item in features):
        return [item for item in features if isinstance(item, dict)]

    evolved_path = profile_path.with_name("evolved_task.json")
    try:
        evolved = json.loads(evolved_path.read_text())
    except (OSError, json.JSONDecodeError):
        return []
    if not isinstance(evolved, dict):
        return []
    coverage = as_dict(evolved.get("taxonomy_coverage"))
    covered = coverage.get("covered") or []
    return [item for item in covered if isinstance(item, dict)]


def load_profiles(task_root: Path, target_round_number: int) -> LoadResult:
    records: list[ProfileRecord] = []
    issues: list[dict[str, str]] = []
    # Support both the historical flat layout
    #   <agent>/<task-id>-eN/capability_profile.json
    # and the current round-scoped layout
    #   <agent>/eN/tasks/<task-id>-eN/capability_profile.json.
    candidate_paths = {
        *task_root.glob("*-e*/capability_profile.json"),
        *task_root.glob("e*/tasks/*-e*/capability_profile.json"),
    }
    paths = sorted(
        path
        for path in candidate_paths
        if re.fullmatch(r".+-e\d+", path.parent.name, re.IGNORECASE)
    )
    seen_ids: dict[str, Path] = {}

    for path in paths:
        directory_match = re.search(r"-e(\d+)$", path.parent.name, re.IGNORECASE)
        if directory_match and int(directory_match.group(1)) > target_round_number:
            continue
        try:
            data = json.loads(path.read_text())
        except (OSError, json.JSONDecodeError) as exc:
            issues.append({"path": str(path), "kind": "invalid_json", "detail": str(exc)})
            continue
        if not isinstance(data, dict):
            issues.append({"path": str(path), "kind": "invalid_profile", "detail": "root is not an object"})
            continue

        round_id = profile_round(data, path)
        if round_id is None:
            issues.append({"path": str(path), "kind": "missing_round", "detail": "round not found"})
            continue
        number = round_number(round_id)
        if number > target_round_number:
            continue

        raw_round = data.get("round")
        if isinstance(raw_round, str):
            try:
                normalized_profile_round = normalize_round(raw_round)
            except argparse.ArgumentTypeError:
                normalized_profile_round = None
            if normalized_profile_round != round_id:
                issues.append(
                    {
                        "path": str(path),
                        "kind": "round_mismatch",
                        "detail": f"profile={raw_round}, directory={round_id}",
                    }
                )
        else:
            issues.append(
                {
                    "path": str(path),
                    "kind": "missing_round_field",
                    "detail": f"using directory round {round_id}",
                }
            )

        software = canonical_software(data)
        if software is None:
            issues.append({"path": str(path), "kind": "missing_software", "detail": "software not found"})
            continue

        evol_id = str(data.get("evol_id") or path.parent.name)
        evol_round_match = re.search(r"-e(\d+)$", evol_id, re.IGNORECASE)
        if evol_round_match and int(evol_round_match.group(1)) != number:
            issues.append(
                {
                    "path": str(path),
                    "kind": "evol_id_round_mismatch",
                    "detail": f"evol_id={evol_id}, directory={round_id}",
                }
            )
        if evol_id in seen_ids:
            issues.append(
                {
                    "path": str(path),
                    "kind": "duplicate_evol_id",
                    "detail": f"also present at {seen_ids[evol_id]}",
                }
            )
            continue
        seen_ids[evol_id] = path

        raw_feature_profile = data.get("feature_profile")
        if not isinstance(raw_feature_profile, dict):
            issues.append(
                {
                    "path": str(path),
                    "kind": "invalid_feature_profile",
                    "detail": "feature_profile is not an object",
                }
            )
        raw_required_features = as_dict(raw_feature_profile).get("required_features")
        if raw_required_features is not None and not isinstance(raw_required_features, list):
            issues.append(
                {
                    "path": str(path),
                    "kind": "invalid_required_features",
                    "detail": "required_features is not a list",
                }
            )

        feature_set: set[tuple[str, str]] = set()
        for item in feature_rows(data, path):
            category = item.get("category")
            operation = item.get("operation")
            if isinstance(category, str) and category.strip():
                feature_set.add((category, operation if isinstance(operation, str) else ""))

        action_profile = as_dict(data.get("action_profile"))
        raw_actions = action_profile.get("required_action_families") or []
        actions = {action for action in raw_actions if isinstance(action, str)}
        unknown_actions = sorted(actions - set(ACTION_FAMILIES))
        if unknown_actions:
            issues.append(
                {
                    "path": str(path),
                    "kind": "unknown_action_family",
                    "detail": ", ".join(unknown_actions),
                }
            )

        schema = data.get("schema_version")
        if schema != "diagnostic_capability_profile.v3":
            issues.append(
                {
                    "path": str(path),
                    "kind": "non_v3_schema",
                    "detail": str(schema or "missing"),
                }
            )

        primary_dimension = data.get("primary_dimension")
        if primary_dimension not in DIMENSIONS:
            issues.append(
                {
                    "path": str(path),
                    "kind": "invalid_primary_dimension",
                    "detail": str(primary_dimension or "missing"),
                }
            )
        realized_intensity = data.get("realized_intensity")
        if realized_intensity is None and primary_dimension in DIMENSIONS:
            realized_intensity = as_dict(data.get("dimension_scores")).get(primary_dimension)
        if (
            not isinstance(realized_intensity, int)
            or isinstance(realized_intensity, bool)
            or not 1 <= realized_intensity <= 5
        ):
            issues.append(
                {
                    "path": str(path),
                    "kind": "invalid_primary_intensity",
                    "detail": str(realized_intensity),
                }
            )

        dimension_scores = data.get("dimension_scores")
        if not isinstance(dimension_scores, dict):
            issues.append(
                {
                    "path": str(path),
                    "kind": "invalid_dimension_scores",
                    "detail": "dimension_scores is not an object",
                }
            )
        else:
            for dimension in DIMENSIONS:
                score = dimension_scores.get(dimension)
                if (
                    not isinstance(score, int)
                    or isinstance(score, bool)
                    or not 0 <= score <= 5
                ):
                    issues.append(
                        {
                            "path": str(path),
                            "kind": "invalid_dimension_score",
                            "detail": f"{dimension}={score}",
                        }
                    )

        raw_base_family = data.get("base_task_family") or data.get("source_task_id")
        base_task_family = str(raw_base_family) if raw_base_family else re.sub(r"-e\d+$", "", evol_id)

        records.append(
            ProfileRecord(
                path=path,
                data=data,
                round=round_id,
                round_number=number,
                evol_id=evol_id,
                base_task_family=base_task_family,
                software=software,
                features=feature_set,
                actions=actions & set(ACTION_FAMILIES),
            )
        )

    return LoadResult(records=records, issues=issues, discovered_files=len(paths))


def load_taxonomy(path: Path) -> Taxonomy | None:
    if not path.is_file():
        return None
    try:
        import yaml
    except ImportError as exc:  # pragma: no cover - environment issue
        raise RuntimeError("PyYAML is required to read feature taxonomies") from exc
    try:
        data = yaml.safe_load(path.read_text()) or {}
    except (OSError, yaml.YAMLError) as exc:
        raise RuntimeError(f"failed to load taxonomy {path}: {exc}") from exc

    categories: set[str] = set()
    operations: set[tuple[str, str]] = set()
    if not isinstance(data, dict):
        return Taxonomy(path=path, categories=categories, operations=operations)
    for category, category_body in data.items():
        if not isinstance(category_body, dict):
            continue
        subcategories = category_body.get("subcategories") or {}
        if not isinstance(subcategories, dict):
            continue
        for subcategory, subcategory_body in subcategories.items():
            leaf = f"{category}/{subcategory}"
            categories.add(leaf)
            if not isinstance(subcategory_body, dict):
                continue
            for operation in subcategory_body.get("operations") or []:
                if isinstance(operation, str):
                    operations.add((leaf, operation))
    return Taxonomy(path=path, categories=categories, operations=operations)


def taxonomy_for_software(
    taxonomy_dir: Path, software: str, cache: dict[str, Taxonomy | None]
) -> Taxonomy | None:
    aliases = {"code": "vscode"}
    taxonomy_name = aliases.get(software, software)
    if taxonomy_name not in cache:
        cache[taxonomy_name] = load_taxonomy(taxonomy_dir / f"{taxonomy_name}.yaml")
    return cache[taxonomy_name]


def primary_cell(record: ProfileRecord) -> tuple[str, int] | None:
    dimension = record.data.get("primary_dimension")
    intensity = record.data.get("realized_intensity")
    if intensity is None:
        scores = as_dict(record.data.get("dimension_scores"))
        intensity = scores.get(dimension)
    if (
        dimension not in DIMENSIONS
        or not isinstance(intensity, int)
        or isinstance(intensity, bool)
    ):
        return None
    if intensity < 1 or intensity > 5:
        return None
    return dimension, intensity


def all_dimension_cells(record: ProfileRecord) -> set[tuple[str, int]]:
    scores = as_dict(record.data.get("dimension_scores"))
    cells = set()
    for dimension in DIMENSIONS:
        intensity = scores.get(dimension)
        if isinstance(intensity, int) and not isinstance(intensity, bool) and 1 <= intensity <= 5:
            cells.add((dimension, intensity))
    return cells


def feature_sets(records: Iterable[ProfileRecord]) -> tuple[set[tuple[str, str]], set[tuple[str, str, str]]]:
    categories: set[tuple[str, str]] = set()
    operations: set[tuple[str, str, str]] = set()
    for record in records:
        for category, operation in record.features:
            categories.add((record.software, category))
            if operation:
                operations.add((record.software, category, operation))
    return categories, operations


def feature_match_sets(
    records: Iterable[ProfileRecord], taxonomy_dir: Path, *, require_grounded: bool = True
) -> tuple[set[tuple[str, str]], set[tuple[str, str, str]], set[tuple[str, str]], set[tuple[str, str, str]]]:
    matched_categories: set[tuple[str, str]] = set()
    matched_operations: set[tuple[str, str, str]] = set()
    unmatched_categories: set[tuple[str, str]] = set()
    unmatched_operations: set[tuple[str, str, str]] = set()
    cache: dict[str, Taxonomy | None] = {}
    for record in records:
        taxonomy = taxonomy_for_software(taxonomy_dir, record.software, cache)
        taxonomy_status = as_dict(record.data.get("feature_profile")).get("taxonomy_status")
        grounded = not require_grounded or taxonomy_status == "grounded"
        for category, operation in record.features:
            category_key = (record.software, category)
            operation_key = (record.software, category, operation)
            if grounded and taxonomy is not None and category in taxonomy.categories:
                matched_categories.add(category_key)
            else:
                unmatched_categories.add(category_key)
            if operation:
                if grounded and taxonomy is not None and (category, operation) in taxonomy.operations:
                    matched_operations.add(operation_key)
                else:
                    unmatched_operations.add(operation_key)
    return matched_categories, matched_operations, unmatched_categories, unmatched_operations


def load_round0_feature_map(
    path: Path,
    taxonomy_dir: Path,
    expected_task_ids: set[str],
) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    entries: list[dict[str, Any]] = []
    issues: list[dict[str, str]] = []
    if not path.is_file():
        return entries, [
            {"path": str(path), "kind": "missing_round0_feature_map", "detail": "file not found"}
        ]
    cache: dict[str, Taxonomy | None] = {}
    seen: set[str] = set()
    for line_number, line in enumerate(path.read_text().splitlines(), 1):
        if not line.strip():
            continue
        try:
            entry = json.loads(line)
        except json.JSONDecodeError as exc:
            issues.append(
                {
                    "path": f"{path}:{line_number}",
                    "kind": "invalid_round0_map_json",
                    "detail": str(exc),
                }
            )
            continue
        if not isinstance(entry, dict):
            issues.append(
                {
                    "path": f"{path}:{line_number}",
                    "kind": "invalid_round0_map_entry",
                    "detail": "entry is not an object",
                }
            )
            continue
        task_id = entry.get("source_task_id")
        software = entry.get("software")
        if not isinstance(task_id, str) or not isinstance(software, str):
            issues.append(
                {
                    "path": f"{path}:{line_number}",
                    "kind": "invalid_round0_map_identity",
                    "detail": "source_task_id/software missing",
                }
            )
            continue
        # The default sidecar is global and may contain mappings for other
        # agents/campaign subsets.  Those entries are intentionally ignored.
        if task_id not in expected_task_ids:
            continue
        if task_id in seen:
            issues.append(
                {
                    "path": f"{path}:{line_number}",
                    "kind": "duplicate_round0_map_task",
                    "detail": task_id,
                }
            )
            continue
        seen.add(task_id)
        if entry.get("schema_version") != ROUND0_MAP_SCHEMA:
            issues.append(
                {
                    "path": f"{path}:{line_number}",
                    "kind": "invalid_round0_map_schema",
                    "detail": f"{task_id}: {entry.get('schema_version')}",
                }
            )
            continue
        status = entry.get("mapping_status")
        if status not in ROUND0_MAP_STATUSES:
            issues.append(
                {
                    "path": f"{path}:{line_number}",
                    "kind": "invalid_round0_mapping_status",
                    "detail": f"{task_id}: {status}",
                }
            )
            continue
        raw_features = entry.get("required_features")
        if not isinstance(raw_features, list):
            issues.append(
                {
                    "path": f"{path}:{line_number}",
                    "kind": "invalid_round0_required_features",
                    "detail": f"{task_id}: required_features is not a list",
                }
            )
            continue
        taxonomy = taxonomy_for_software(taxonomy_dir, software, cache)
        taxonomy_hash = entry.get("taxonomy_sha256")
        if taxonomy is not None and isinstance(taxonomy_hash, str):
            if sha256(taxonomy.path) != taxonomy_hash:
                issues.append(
                    {
                        "path": f"{path}:{line_number}",
                        "kind": "stale_round0_taxonomy_hash",
                        "detail": f"{task_id}: {taxonomy.path}",
                    }
                )
        source_path_value = entry.get("source_task_path")
        source_hash = entry.get("source_sha256")
        if isinstance(source_path_value, str) and isinstance(source_hash, str):
            source_path = Path(source_path_value)
            if not source_path.is_absolute():
                source_path = PROJECT_ROOT / source_path
            if not source_path.is_file():
                issues.append(
                    {
                        "path": f"{path}:{line_number}",
                        "kind": "missing_round0_source_task",
                        "detail": f"{task_id}: {source_path}",
                    }
                )
            elif sha256(source_path) != source_hash:
                issues.append(
                    {
                        "path": f"{path}:{line_number}",
                        "kind": "stale_round0_source_hash",
                        "detail": f"{task_id}: {source_path}",
                    }
                )
        valid_features = []
        for feature_index, feature in enumerate(raw_features):
            if not isinstance(feature, dict):
                issues.append(
                    {
                        "path": f"{path}:{line_number}",
                        "kind": "invalid_round0_feature",
                        "detail": f"{task_id} feature[{feature_index}] is not an object",
                    }
                )
                continue
            category = feature.get("category")
            operation = feature.get("operation")
            confidence = feature.get("confidence")
            if confidence not in {"high", "medium"}:
                issues.append(
                    {
                        "path": f"{path}:{line_number}",
                        "kind": "invalid_round0_feature_confidence",
                        "detail": f"{task_id} feature[{feature_index}]={confidence}",
                    }
                )
                continue
            if (
                taxonomy is None
                or not isinstance(category, str)
                or not isinstance(operation, str)
                or category not in taxonomy.categories
                or (category, operation) not in taxonomy.operations
            ):
                issues.append(
                    {
                        "path": f"{path}:{line_number}",
                        "kind": "round0_taxonomy_mismatch",
                        "detail": f"{task_id}: {category} / {operation}",
                    }
                )
                continue
            valid_features.append(feature)
        normalized = dict(entry)
        normalized["required_features"] = valid_features
        entries.append(normalized)

    missing = sorted(expected_task_ids - seen)
    if missing:
        issues.append(
            {
                "path": str(path),
                "kind": "missing_round0_map_tasks",
                "detail": ",".join(missing),
            }
        )
    return entries, issues


def mapped_feature_sets(
    entries: Iterable[dict[str, Any]], confidences: set[str]
) -> tuple[set[tuple[str, str]], set[tuple[str, str, str]]]:
    categories = set()
    operations = set()
    for entry in entries:
        if entry.get("mapping_status") == "infeasible":
            continue
        software = entry.get("software")
        for feature in entry.get("required_features") or []:
            if feature.get("confidence") not in confidences:
                continue
            category = feature.get("category")
            operation = feature.get("operation")
            categories.add((software, category))
            operations.add((software, category, operation))
    return categories, operations


def macro_category_coverage(
    categories: set[tuple[str, str]], taxonomies: dict[str, Taxonomy | None]
) -> float | None:
    percentages = []
    for software, taxonomy in taxonomies.items():
        if taxonomy is None or not taxonomy.categories:
            continue
        covered = {category for sw, category in categories if sw == software}
        percentages.append(100.0 * len(covered & taxonomy.categories) / len(taxonomy.categories))
    return mean(percentages)


def round0_feature_comparison(
    entries: list[dict[str, Any]],
    evolved_records: list[ProfileRecord],
    taxonomy_dir: Path,
    taxonomies: dict[str, Taxonomy | None],
    taxonomy_category_total: int,
    taxonomy_operation_total: int,
) -> dict[str, Any]:
    strict_categories, strict_operations = mapped_feature_sets(entries, {"high"})
    inclusive_categories, inclusive_operations = mapped_feature_sets(entries, {"high", "medium"})
    infeasible_ids = {
        str(entry.get("source_task_id"))
        for entry in entries
        if entry.get("mapping_status") == "infeasible"
    }
    paired_records = [
        record for record in evolved_records if record.base_task_family not in infeasible_ids
    ]
    repair_records = [
        record for record in evolved_records if record.base_task_family in infeasible_ids
    ]
    evolved_categories, evolved_operations, _, _ = feature_match_sets(paired_records, taxonomy_dir)
    repair_categories, repair_operations, _, _ = feature_match_sets(repair_records, taxonomy_dir)
    statuses = Counter(str(entry.get("mapping_status") or "unknown") for entry in entries)

    def comparison_block(
        source_categories: set[tuple[str, str]],
        source_operations: set[tuple[str, str, str]],
    ) -> dict[str, Any]:
        return {
            "round0_category_count": len(source_categories),
            "evolved_category_count": len(evolved_categories),
            "new_categories": jsonable_cells(evolved_categories - source_categories),
            "retained_categories": jsonable_cells(evolved_categories & source_categories),
            "lost_categories": jsonable_cells(source_categories - evolved_categories),
            "round0_category_coverage_pct": pct(len(source_categories), taxonomy_category_total),
            "evolved_category_coverage_pct": pct(len(evolved_categories), taxonomy_category_total),
            "category_coverage_gain_pp": round(
                100.0 * (len(evolved_categories) - len(source_categories)) / taxonomy_category_total,
                2,
            ) if taxonomy_category_total else None,
            "category_expansion_pct": pct(len(evolved_categories - source_categories), len(source_categories)),
            "net_category_growth_pct": pct(
                len(evolved_categories) - len(source_categories), len(source_categories)
            ),
            "category_retention_pct": pct(
                len(evolved_categories & source_categories), len(source_categories)
            ),
            "round0_operation_count": len(source_operations),
            "evolved_operation_count": len(evolved_operations),
            "new_operations": jsonable_cells(evolved_operations - source_operations),
            "retained_operations": jsonable_cells(evolved_operations & source_operations),
            "lost_operations": jsonable_cells(source_operations - evolved_operations),
            "round0_operation_coverage_pct": pct(len(source_operations), taxonomy_operation_total),
            "evolved_operation_coverage_pct": pct(len(evolved_operations), taxonomy_operation_total),
            "operation_coverage_gain_pp": round(
                100.0 * (len(evolved_operations) - len(source_operations)) / taxonomy_operation_total,
                2,
            ) if taxonomy_operation_total else None,
            "net_operation_growth_pct": pct(
                len(evolved_operations) - len(source_operations), len(source_operations)
            ),
            "operation_retention_pct": pct(
                len(evolved_operations & source_operations), len(source_operations)
            ),
            "round0_macro_category_coverage_pct": macro_category_coverage(source_categories, taxonomies),
            "evolved_macro_category_coverage_pct": macro_category_coverage(evolved_categories, taxonomies),
        }

    strict_block = comparison_block(strict_categories, strict_operations)
    inclusive_block = comparison_block(inclusive_categories, inclusive_operations)
    return {
        "schema_version": "diagnostic_round0_feature_comparison.v1",
        "mapped_task_count": len(entries),
        "paired_valid_lineage_count": len(paired_records),
        "excluded_infeasible_lineage_count": len(repair_records),
        "mapping_status": sorted_counter(statuses),
        "taxonomy_universe_scope": "taxonomy_dir_all_selected_software",
        "strict_high_confidence": strict_block,
        "inclusive_high_and_medium": inclusive_block,
        "growth_bounds": {
            "category_new_count_lower": len(inclusive_block["new_categories"]),
            "category_new_count_upper": len(strict_block["new_categories"]),
            "category_coverage_gain_pp_lower": inclusive_block["category_coverage_gain_pp"],
            "category_coverage_gain_pp_upper": strict_block["category_coverage_gain_pp"],
            "operation_new_count_lower": len(inclusive_block["new_operations"]),
            "operation_new_count_upper": len(strict_block["new_operations"]),
            "operation_coverage_gain_pp_lower": inclusive_block["operation_coverage_gain_pp"],
            "operation_coverage_gain_pp_upper": strict_block["operation_coverage_gain_pp"],
            "interpretation": (
                "High+medium is the conservative lower bound; high-only is the possible-growth "
                "upper bound because medium-confidence Round0 labels may already cover the feature."
            ),
        },
        "feasibility_repair_descendants": {
            "source_task_ids": sorted(infeasible_ids),
            "category_count": len(repair_categories),
            "operation_count": len(repair_operations),
            "categories": jsonable_cells(repair_categories),
            "operations": jsonable_cells(repair_operations),
        },
    }


def round_snapshot(records: list[ProfileRecord], taxonomy_dir: Path) -> dict[str, Any]:
    software_counts = Counter(record.software for record in records)
    primary_counts = Counter()
    primary_cells = set()
    all_cells = set()
    software_primary_cells = set()
    software_primary_intensity_cells = set()
    action_counts = Counter()
    families_by_cell: dict[tuple[str, int], set[str]] = defaultdict(set)

    for record in records:
        cell = primary_cell(record)
        if cell is not None:
            dimension, intensity = cell
            primary_counts[dimension] += 1
            primary_cells.add(cell)
            software_primary_cells.add((record.software, dimension))
            software_primary_intensity_cells.add((record.software, dimension, intensity))
            families_by_cell[cell].add(record.base_task_family)
        all_cells.update(all_dimension_cells(record))
        action_counts.update(record.actions)

    well_sampled_cells = {
        cell
        for cell in primary_cells
        if sum(1 for record in records if primary_cell(record) == cell) >= 3
        and len(families_by_cell[cell]) >= 2
    }
    categories, operations = feature_sets(records)
    matched_cats, matched_ops, unmatched_cats, unmatched_ops = feature_match_sets(records, taxonomy_dir)
    taxonomy_status = Counter(
        str(as_dict(record.data.get("feature_profile")).get("taxonomy_status") or "missing")
        for record in records
    )
    evaluator_status = Counter(
        str(as_dict(record.data.get("validity")).get("evaluator_status") or "unknown")
        for record in records
    )

    return {
        "task_count": len(records),
        "base_task_family_count": len({record.base_task_family for record in records}),
        "software_count": len(software_counts),
        "software_distribution": sorted_counter(software_counts),
        "taxonomy_status": sorted_counter(taxonomy_status),
        "evaluator_status_from_profile": sorted_counter(evaluator_status),
        "feature_categories": categories,
        "feature_operations": operations,
        "matched_feature_categories": matched_cats,
        "matched_feature_operations": matched_ops,
        "unmatched_feature_categories": unmatched_cats,
        "unmatched_feature_operations": unmatched_ops,
        "primary_distribution": sorted_counter(primary_counts),
        "primary_effective_dimension_count": effective_number(primary_counts),
        "primary_dimensions_covered": len(primary_counts),
        "primary_cells": primary_cells,
        "well_sampled_primary_cells": well_sampled_cells,
        "all_dimension_cells": all_cells,
        "software_primary_cells": software_primary_cells,
        "software_primary_intensity_cells": software_primary_intensity_cells,
        "action_distribution": sorted_counter(action_counts),
        "action_families_covered": len(action_counts),
    }


def taxonomy_totals(
    records: Iterable[ProfileRecord], taxonomy_dir: Path
) -> tuple[dict[str, Taxonomy | None], int, int]:
    cache: dict[str, Taxonomy | None] = {}
    taxonomy_software = {path.stem for path in taxonomy_dir.glob("*.yaml")}
    by_software = {}
    for software in sorted({record.software for record in records} | taxonomy_software):
        by_software[software] = taxonomy_for_software(taxonomy_dir, software, cache)
    category_total = sum(len(taxonomy.categories) for taxonomy in by_software.values() if taxonomy)
    operation_total = sum(len(taxonomy.operations) for taxonomy in by_software.values() if taxonomy)
    return by_software, category_total, operation_total


def serializable_snapshot(snapshot: dict[str, Any], taxonomy_category_total: int, taxonomy_operation_total: int) -> dict[str, Any]:
    result = dict(snapshot)
    for key in (
        "feature_categories",
        "feature_operations",
        "matched_feature_categories",
        "matched_feature_operations",
        "unmatched_feature_categories",
        "unmatched_feature_operations",
        "primary_cells",
        "well_sampled_primary_cells",
        "all_dimension_cells",
        "software_primary_cells",
        "software_primary_intensity_cells",
    ):
        result[key] = jsonable_cells(snapshot[key])
    result["taxonomy_category_total"] = taxonomy_category_total
    result["taxonomy_operation_total"] = taxonomy_operation_total
    result["matched_category_coverage_pct"] = pct(
        len(snapshot["matched_feature_categories"]), taxonomy_category_total
    )
    result["matched_operation_coverage_pct"] = pct(
        len(snapshot["matched_feature_operations"]), taxonomy_operation_total
    )
    result["primary_dimension_coverage_pct"] = pct(snapshot["primary_dimensions_covered"], len(DIMENSIONS))
    result["primary_cell_coverage_pct"] = pct(len(snapshot["primary_cells"]), len(DIMENSIONS) * 5)
    result["all_dimension_cell_coverage_pct"] = pct(len(snapshot["all_dimension_cells"]), len(DIMENSIONS) * 5)
    result["action_family_coverage_pct"] = pct(snapshot["action_families_covered"], len(ACTION_FAMILIES))
    return result


def dimension_comparison(records: list[ProfileRecord]) -> dict[str, dict[str, Any]]:
    comparison = {}
    for dimension in DIMENSIONS:
        source_values = []
        evolved_values = []
        paired_source_values = []
        paired_evolved_values = []
        deltas = []
        for record in records:
            source = as_dict(record.data.get("source_dimension_scores")).get(dimension)
            evolved = as_dict(record.data.get("dimension_scores")).get(dimension)
            if isinstance(source, (int, float)):
                source_values.append(float(source))
            if isinstance(evolved, (int, float)):
                evolved_values.append(float(evolved))
            if isinstance(source, (int, float)) and isinstance(evolved, (int, float)):
                paired_source_values.append(float(source))
                paired_evolved_values.append(float(evolved))
                deltas.append(float(evolved) - float(source))
        comparison[dimension] = {
            "source_available_mean": mean(source_values),
            "evolved_all_mean": mean(evolved_values),
            "source_paired_mean": mean(paired_source_values),
            "evolved_paired_mean": mean(paired_evolved_values),
            "paired_mean_delta": mean(deltas),
            "paired_samples": len(deltas),
            "missing_source_comparisons": len(records) - len(deltas),
            "evolved_at_intensity_3_plus": sum(value >= 3 for value in evolved_values),
            "evolved_at_intensity_4_plus": sum(value >= 4 for value in evolved_values),
        }
    return comparison


def source_round_comparison(records: list[ProfileRecord]) -> dict[str, Any]:
    source_cells: set[tuple[str, int]] = set()
    evolved_cells: set[tuple[str, int]] = set()
    full_pairs: list[tuple[int, int]] = []
    source_high_demand = {"intensity_3_plus": 0, "intensity_4_plus": 0}
    evolved_high_demand = {"intensity_3_plus": 0, "intensity_4_plus": 0}

    for record in records:
        source_scores = as_dict(record.data.get("source_dimension_scores"))
        evolved_scores = as_dict(record.data.get("dimension_scores"))
        source_complete = all(
            isinstance(source_scores.get(dimension), int)
            and not isinstance(source_scores.get(dimension), bool)
            for dimension in DIMENSIONS
        )
        evolved_complete = all(
            isinstance(evolved_scores.get(dimension), int)
            and not isinstance(evolved_scores.get(dimension), bool)
            for dimension in DIMENSIONS
        )
        if source_complete and evolved_complete:
            full_pairs.append(
                (
                    sum(source_scores[dimension] for dimension in DIMENSIONS),
                    sum(evolved_scores[dimension] for dimension in DIMENSIONS),
                )
            )
        for dimension in DIMENSIONS:
            source = source_scores.get(dimension)
            evolved = evolved_scores.get(dimension)
            if isinstance(source, int) and not isinstance(source, bool):
                if 1 <= source <= 5:
                    source_cells.add((dimension, source))
                if source >= 3:
                    source_high_demand["intensity_3_plus"] += 1
                if source >= 4:
                    source_high_demand["intensity_4_plus"] += 1
            if isinstance(evolved, int) and not isinstance(evolved, bool):
                if 1 <= evolved <= 5:
                    evolved_cells.add((dimension, evolved))
                if evolved >= 3:
                    evolved_high_demand["intensity_3_plus"] += 1
                if evolved >= 4:
                    evolved_high_demand["intensity_4_plus"] += 1

    return {
        "source_profiles_with_all_dimensions": len(full_pairs),
        "source_positive_dimension_cells": jsonable_cells(source_cells),
        "evolved_positive_dimension_cells": jsonable_cells(evolved_cells),
        "source_positive_dimension_cell_count": len(source_cells),
        "evolved_positive_dimension_cell_count": len(evolved_cells),
        "new_positive_dimension_cells": jsonable_cells(evolved_cells - source_cells),
        "lost_positive_dimension_cells": jsonable_cells(source_cells - evolved_cells),
        "retained_positive_dimension_cells": jsonable_cells(source_cells & evolved_cells),
        "source_high_demand_occurrences": source_high_demand,
        "evolved_high_demand_occurrences": evolved_high_demand,
        "paired_total_demand": {
            "samples": len(full_pairs),
            "source_mean": mean(source for source, _ in full_pairs),
            "evolved_mean": mean(evolved for _, evolved in full_pairs),
            "increased_tasks": sum(evolved > source for source, evolved in full_pairs),
            "unchanged_tasks": sum(evolved == source for source, evolved in full_pairs),
            "decreased_tasks": sum(evolved < source for source, evolved in full_pairs),
        },
    }


def build_trend(
    records: list[ProfileRecord], target_round_number: int, taxonomy_dir: Path
) -> tuple[list[dict[str, Any]], dict[int, dict[str, Any]]]:
    trend = []
    snapshots = {}
    previous_cumulative = None
    for number in sorted({record.round_number for record in records if record.round_number <= target_round_number}):
        current_records = [record for record in records if record.round_number == number]
        cumulative_records = [record for record in records if record.round_number <= number]
        current = round_snapshot(current_records, taxonomy_dir)
        cumulative = round_snapshot(cumulative_records, taxonomy_dir)
        snapshots[number] = {"current": current, "cumulative": cumulative}
        previous = previous_cumulative or {
            "matched_feature_categories": set(),
            "matched_feature_operations": set(),
            "primary_cells": set(),
            "software_primary_intensity_cells": set(),
        }
        trend.append(
            {
                "round": f"e{number}",
                "tasks_in_round": len(current_records),
                "cumulative_tasks": len(cumulative_records),
                "new_matched_feature_categories": len(
                    cumulative["matched_feature_categories"] - previous["matched_feature_categories"]
                ),
                "cumulative_matched_feature_categories": len(cumulative["matched_feature_categories"]),
                "new_matched_feature_operations": len(
                    cumulative["matched_feature_operations"] - previous["matched_feature_operations"]
                ),
                "cumulative_matched_feature_operations": len(cumulative["matched_feature_operations"]),
                "new_primary_cells": len(cumulative["primary_cells"] - previous["primary_cells"]),
                "cumulative_primary_cells": len(cumulative["primary_cells"]),
                "new_software_primary_intensity_cells": len(
                    cumulative["software_primary_intensity_cells"]
                    - previous["software_primary_intensity_cells"]
                ),
                "cumulative_software_primary_intensity_cells": len(
                    cumulative["software_primary_intensity_cells"]
                ),
            }
        )
        previous_cumulative = cumulative
    return trend, snapshots


def write_feature_csv(
    path: Path,
    current_records: list[ProfileRecord],
    cumulative_records: list[ProfileRecord],
    previous_records: list[ProfileRecord],
    taxonomy_dir: Path,
) -> None:
    current_categories, current_operations = feature_sets(current_records)
    cumulative_categories, cumulative_operations = feature_sets(cumulative_records)
    previous_categories, previous_operations = feature_sets(previous_records)
    cache: dict[str, Taxonomy | None] = {}
    rows = []
    software_scope = {record.software for record in cumulative_records} | {
        path.stem for path in taxonomy_dir.glob("*.yaml")
    }
    for software in sorted(software_scope):
        taxonomy = taxonomy_for_software(taxonomy_dir, software, cache)
        taxonomy_categories = taxonomy.categories if taxonomy else set()
        taxonomy_operations = taxonomy.operations if taxonomy else set()
        current_cat = {category for sw, category in current_categories if sw == software}
        cumulative_cat = {category for sw, category in cumulative_categories if sw == software}
        previous_cat = {category for sw, category in previous_categories if sw == software}
        current_ops = {(category, operation) for sw, category, operation in current_operations if sw == software}
        cumulative_ops = {(category, operation) for sw, category, operation in cumulative_operations if sw == software}
        previous_ops = {(category, operation) for sw, category, operation in previous_operations if sw == software}
        matched_cumulative_cat = cumulative_cat & taxonomy_categories
        matched_cumulative_ops = cumulative_ops & taxonomy_operations
        rows.append(
            {
                "software": software,
                "tasks_in_round": sum(record.software == software for record in current_records),
                "cumulative_tasks": sum(record.software == software for record in cumulative_records),
                "taxonomy_categories": len(taxonomy_categories),
                "reported_categories_in_round": len(current_cat),
                "new_categories_in_round": len(current_cat - previous_cat),
                "cumulative_reported_categories": len(cumulative_cat),
                "cumulative_matched_categories": len(matched_cumulative_cat),
                "category_coverage_pct": pct(len(matched_cumulative_cat), len(taxonomy_categories)),
                "unmatched_categories": len(cumulative_cat - taxonomy_categories),
                "taxonomy_operations": len(taxonomy_operations),
                "reported_operations_in_round": len(current_ops),
                "new_operations_in_round": len(current_ops - previous_ops),
                "cumulative_reported_operations": len(cumulative_ops),
                "cumulative_matched_operations": len(matched_cumulative_ops),
                "operation_coverage_pct": pct(len(matched_cumulative_ops), len(taxonomy_operations)),
                "unmatched_operations": len(cumulative_ops - taxonomy_operations),
            }
        )
    fieldnames = list(rows[0]) if rows else ["software"]
    with path.open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def write_capability_csv(
    path: Path,
    current_records: list[ProfileRecord],
    cumulative_records: list[ProfileRecord],
) -> None:
    rows = []
    for dimension in DIMENSIONS:
        for intensity in range(1, 6):
            current_matches = [
                record for record in current_records if primary_cell(record) == (dimension, intensity)
            ]
            cumulative_matches = [
                record for record in cumulative_records if primary_cell(record) == (dimension, intensity)
            ]
            families = {record.base_task_family for record in cumulative_matches}
            rows.append(
                {
                    "dimension": dimension,
                    "intensity": intensity,
                    "tasks_in_round": len(current_matches),
                    "cumulative_tasks": len(cumulative_matches),
                    "independent_task_families": len(families),
                    "software_count": len({record.software for record in cumulative_matches}),
                    "occupied": int(bool(cumulative_matches)),
                    "well_sampled_demand_cell": int(len(cumulative_matches) >= 3 and len(families) >= 2),
                }
            )
    with path.open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def markdown_pct(value: float | None) -> str:
    return "n/a" if value is None else f"{value:.1f}%"


def write_markdown(
    path: Path,
    agent: str,
    round_id: str,
    task_root: Path,
    current: dict[str, Any],
    cumulative: dict[str, Any],
    trend: list[dict[str, Any]],
    comparison: dict[str, dict[str, Any]],
    source_comparison: dict[str, Any],
    round0_feature_comparison_data: dict[str, Any] | None,
    taxonomy_category_total: int,
    taxonomy_operation_total: int,
    issues: list[dict[str, str]],
) -> None:
    lines = [
        f"# Diagnostic Task-Demand Coverage - {agent} {round_id}",
        "",
        "> This report measures planned task-demand coverage. It does not claim evaluated agent ability; ",
        "> ability boundaries require valid verifier-backed rollout observations.",
        "",
        "## Summary",
        "",
        f"- Task root: `{task_root}`",
        f"- Tasks in {round_id}: {current['task_count']}",
        f"- Cumulative tasks: {cumulative['task_count']}",
        f"- Software covered: {cumulative['software_count']}",
        f"- Matched taxonomy categories: {len(cumulative['matched_feature_categories'])}/{taxonomy_category_total} "
        f"({markdown_pct(pct(len(cumulative['matched_feature_categories']), taxonomy_category_total))})",
        f"- Matched taxonomy operations: {len(cumulative['matched_feature_operations'])}/{taxonomy_operation_total} "
        f"({markdown_pct(pct(len(cumulative['matched_feature_operations']), taxonomy_operation_total))})",
        f"- Primary dimensions covered: {cumulative['primary_dimensions_covered']}/{len(DIMENSIONS)}",
        f"- Primary dimension-intensity cells: {len(cumulative['primary_cells'])}/{len(DIMENSIONS) * 5}",
        f"- Well-sampled demand cells: {len(cumulative['well_sampled_primary_cells'])}/{len(DIMENSIONS) * 5}",
        f"- Required action families covered: {cumulative['action_families_covered']}/{len(ACTION_FAMILIES)}",
        "",
        "## Round-over-round Growth",
        "",
        "| Round | Tasks | New categories | Cumulative categories | New operations | Cumulative operations | New primary cells | Cumulative primary cells |",
        "|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for row in trend:
        lines.append(
            f"| {row['round']} | {row['tasks_in_round']} | {row['new_matched_feature_categories']} | "
            f"{row['cumulative_matched_feature_categories']} | {row['new_matched_feature_operations']} | "
            f"{row['cumulative_matched_feature_operations']} | {row['new_primary_cells']} | "
            f"{row['cumulative_primary_cells']} |"
        )

    lines.extend(
        [
            "",
            "## Capability Demand (All Tasks)",
            "",
            "| Dimension | Primary tasks | Source paired mean | Evolved paired mean | Paired delta | Pairs | All-task intensity 3+ | All-task intensity 4+ |",
            "|---|---:|---:|---:|---:|---:|---:|---:|",
        ]
    )
    for dimension in DIMENSIONS:
        item = comparison[dimension]
        source_mean = "n/a" if item["source_paired_mean"] is None else f"{item['source_paired_mean']:.2f}"
        evolved_mean = "n/a" if item["evolved_paired_mean"] is None else f"{item['evolved_paired_mean']:.2f}"
        delta = "n/a" if item["paired_mean_delta"] is None else f"{item['paired_mean_delta']:+.2f}"
        lines.append(
            f"| `{dimension}` | {current['primary_distribution'].get(dimension, 0)} | "
            f"{source_mean} | {evolved_mean} | {delta} | {item['paired_samples']} | "
            f"{item['evolved_at_intensity_3_plus']} | {item['evolved_at_intensity_4_plus']} |"
        )

    source_label = "round0" if round_id == "e1" else "source round"
    paired_total = source_comparison["paired_total_demand"]
    new_cells = [
        f"`{dimension}@{intensity}`"
        for dimension, intensity in source_comparison["new_positive_dimension_cells"]
    ]
    lines.extend(
        [
            "",
            f"## {source_label} vs {round_id}",
            "",
            f"- Positive dimension-intensity cells: "
            f"{source_comparison['source_positive_dimension_cell_count']}/{len(DIMENSIONS) * 5} "
            f"→ {source_comparison['evolved_positive_dimension_cell_count']}/{len(DIMENSIONS) * 5}.",
            f"- Newly covered cells: {len(source_comparison['new_positive_dimension_cells'])}: "
            f"{', '.join(new_cells) or 'none'}.",
            f"- Lost cells: {len(source_comparison['lost_positive_dimension_cells'])}.",
            f"- Task-dimension occurrences at intensity 3+: "
            f"{source_comparison['source_high_demand_occurrences']['intensity_3_plus']} "
            f"→ {source_comparison['evolved_high_demand_occurrences']['intensity_3_plus']}.",
            f"- Task-dimension occurrences at intensity 4+: "
            f"{source_comparison['source_high_demand_occurrences']['intensity_4_plus']} "
            f"→ {source_comparison['evolved_high_demand_occurrences']['intensity_4_plus']}.",
            f"- Total seven-dimension demand on {paired_total['samples']} fully paired tasks: "
            f"mean {paired_total['source_mean']:.2f} → {paired_total['evolved_mean']:.2f}; "
            f"increased={paired_total['increased_tasks']}, unchanged={paired_total['unchanged_tasks']}, "
            f"decreased={paired_total['decreased_tasks']}.",
        ]
    )
    if round0_feature_comparison_data:
        strict = round0_feature_comparison_data["strict_high_confidence"]
        inclusive = round0_feature_comparison_data["inclusive_high_and_medium"]
        bounds = round0_feature_comparison_data["growth_bounds"]
        repairs = round0_feature_comparison_data["feasibility_repair_descendants"]
        lines.extend(
            [
                "",
                "### Round0 → evolved feature-taxonomy coverage",
                "",
                f"Mapping status: `{round0_feature_comparison_data['mapping_status']}`.",
                "",
                f"Paired valid lineages: {round0_feature_comparison_data['paired_valid_lineage_count']}; "
                f"excluded infeasible source lineages: "
                f"{round0_feature_comparison_data['excluded_infeasible_lineage_count']}.",
                "",
                "| R0 mapping bound | R0 categories | Evolved categories | New | Retained | Lost | Coverage gain | R0 operations | Evolved operations |",
                "|---|---:|---:|---:|---:|---:|---:|---:|---:|",
                f"| High-only (possible-growth upper bound) | {strict['round0_category_count']} | "
                f"{strict['evolved_category_count']} | {len(strict['new_categories'])} | "
                f"{len(strict['retained_categories'])} | {len(strict['lost_categories'])} | "
                f"{strict['category_coverage_gain_pp']:+.2f} pp | {strict['round0_operation_count']} | "
                f"{strict['evolved_operation_count']} |",
                f"| High+medium (conservative lower bound) | {inclusive['round0_category_count']} | "
                f"{inclusive['evolved_category_count']} | {len(inclusive['new_categories'])} | "
                f"{len(inclusive['retained_categories'])} | {len(inclusive['lost_categories'])} | "
                f"{inclusive['category_coverage_gain_pp']:+.2f} pp | "
                f"{inclusive['round0_operation_count']} | {inclusive['evolved_operation_count']} |",
                "",
                f"Defensible category gain range: {bounds['category_coverage_gain_pp_lower']:+.2f} "
                f"to {bounds['category_coverage_gain_pp_upper']:+.2f} pp; newly covered categories: "
                f"{bounds['category_new_count_lower']}–{bounds['category_new_count_upper']}.",
                f"Defensible operation gain range: {bounds['operation_coverage_gain_pp_lower']:+.2f} "
                f"to {bounds['operation_coverage_gain_pp_upper']:+.2f} pp; newly covered operations: "
                f"{bounds['operation_new_count_lower']}–{bounds['operation_new_count_upper']}.",
                f"Macro software category coverage: conservative "
                f"{inclusive['round0_macro_category_coverage_pct']:.2f}% → "
                f"{inclusive['evolved_macro_category_coverage_pct']:.2f}%; high-only bound "
                f"{strict['round0_macro_category_coverage_pct']:.2f}% → "
                f"{strict['evolved_macro_category_coverage_pct']:.2f}%.",
                f"Feasibility-repair descendants are reported separately: {repairs['category_count']} "
                f"categories and {repairs['operation_count']} operations across "
                f"{len(repairs['source_task_ids'])} repaired source tasks.",
            ]
        )
    else:
        lines.extend(
            [
                "",
                "Exact feature-taxonomy growth from round0 is unavailable because no validated Round0 "
                "feature-map sidecar was loaded.",
            ]
        )

    missing_primary = [
        dimension for dimension in DIMENSIONS if dimension not in cumulative["primary_distribution"]
    ]
    lines.extend(
        [
            "",
            f"Missing primary dimensions: {', '.join(f'`{item}`' for item in missing_primary) or 'none'}.",
            "",
            "## Software Distribution",
            "",
            "| Software | Cumulative tasks |",
            "|---|---:|",
        ]
    )
    for software, count in cumulative["software_distribution"].items():
        lines.append(f"| `{software}` | {count} |")

    lines.extend(
        [
            "",
            "## Required Action Exposure",
            "",
            "| Action family | Tasks requiring it |",
            "|---|---:|",
        ]
    )
    for family in ACTION_FAMILIES:
        lines.append(f"| `{family}` | {cumulative['action_distribution'].get(family, 0)} |")

    lines.extend(
        [
            "",
            "## Evidence and Data Quality",
            "",
            f"Profile evaluator status counts: `{cumulative['evaluator_status_from_profile']}`.",
            "These statuses come from task profiles and are not a scan of verifier synthesis outputs.",
            "",
            f"Taxonomy status counts: `{cumulative['taxonomy_status']}`.",
            f"Unmatched reported categories: {len(cumulative['unmatched_feature_categories'])}; "
            f"unmatched reported operations: {len(cumulative['unmatched_feature_operations'])}.",
            f"Loader/schema issues: {len(issues)}.",
            "Missing source-score comparisons by dimension: "
            + ", ".join(
                f"`{dimension}`={comparison[dimension]['missing_source_comparisons']}"
                for dimension in DIMENSIONS
            )
            + ".",
            "",
            "Feature growth relative to the original OSWorld round-0 tasks requires a one-time taxonomy "
            "profile for those source tasks. Dispatch feature hints are not treated as exact source taxonomy labels.",
            "",
        ]
    )
    path.write_text("\n".join(lines))


def path_round_number(path_value: str) -> int | None:
    match = re.search(r"-e(\d+)(?:/|$)", path_value)
    return int(match.group(1)) if match else None


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    task_root = args.task_root.resolve() if args.task_root else (args.root / args.agent).resolve()
    diagnostic_root = task_root.parent
    round0_feature_map_path = (
        args.round0_feature_map.resolve()
        if args.round0_feature_map
        else diagnostic_root / "_source_taxonomy_profiles" / DEFAULT_R0_FEATURE_MAP_NAME
    )
    target_number = round_number(args.round)
    if not task_root.is_dir():
        print(f"Task root does not exist: {task_root}", file=sys.stderr)
        return 2
    if not args.taxonomy_dir.is_dir() or not any(args.taxonomy_dir.glob("*.yaml")):
        print(f"Taxonomy directory has no YAML files: {args.taxonomy_dir}", file=sys.stderr)
        return 2

    loaded = load_profiles(task_root, target_number)
    selected_records = [record for record in loaded.records if record.round_number == target_number]
    if not selected_records:
        print(f"No capability profiles found for {args.round} under {task_root}", file=sys.stderr)
        return 2

    selected_issues = [
        issue
        for issue in loaded.issues
        if path_round_number(issue["path"]) in {None, target_number}
    ]
    if args.strict and selected_issues:
        print(f"Strict mode: {len(selected_issues)} selected-round profile issues", file=sys.stderr)
        return 2

    cumulative_records = [record for record in loaded.records if record.round_number <= target_number]
    previous_records = [record for record in loaded.records if record.round_number < target_number]
    try:
        taxonomies, taxonomy_category_total, taxonomy_operation_total = taxonomy_totals(
            cumulative_records, args.taxonomy_dir
        )
        trend, snapshots = build_trend(cumulative_records, target_number, args.taxonomy_dir)
    except RuntimeError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    current = snapshots[target_number]["current"]
    cumulative = snapshots[target_number]["cumulative"]
    missing_taxonomies = sorted(software for software, taxonomy in taxonomies.items() if taxonomy is None)
    issues = list(loaded.issues)
    issues.extend(
        {
            "path": str(args.taxonomy_dir / f"{software}.yaml"),
            "kind": "missing_taxonomy",
            "detail": software,
        }
        for software in missing_taxonomies
    )
    if args.strict and missing_taxonomies:
        print(
            f"Strict mode: missing taxonomy for {', '.join(missing_taxonomies)}",
            file=sys.stderr,
        )
        return 2

    comparison = dimension_comparison(selected_records)
    source_comparison = source_round_comparison(selected_records)
    expected_round0_ids = {record.base_task_family for record in selected_records}
    round0_entries: list[dict[str, Any]] = []
    round0_map_issues: list[dict[str, str]] = []
    round0_feature_comparison_data = None
    if args.round0_feature_map and not round0_feature_map_path.is_file():
        print(f"Round0 feature map does not exist: {round0_feature_map_path}", file=sys.stderr)
        return 2
    if round0_feature_map_path.is_file():
        round0_entries, round0_map_issues = load_round0_feature_map(
            round0_feature_map_path,
            args.taxonomy_dir,
            expected_round0_ids,
        )
        issues.extend(round0_map_issues)
        if args.strict and round0_map_issues:
            print(
                f"Strict mode: {len(round0_map_issues)} Round0 feature-map issues",
                file=sys.stderr,
            )
            return 2
        round0_feature_comparison_data = round0_feature_comparison(
            round0_entries,
            selected_records,
            args.taxonomy_dir,
            taxonomies,
            taxonomy_category_total,
            taxonomy_operation_total,
        )
    output_dir = (args.output_dir or (task_root / args.round)).resolve()
    output_dir.mkdir(parents=True, exist_ok=True)

    summary = {
        "schema_version": "diagnostic_coverage_summary.v1",
        "measurement_scope": "planned_task_demand",
        "agent": args.agent or task_root.name,
        "round": args.round,
        "task_root": str(task_root),
        "taxonomy_dir": str(args.taxonomy_dir.resolve()),
        "taxonomy_universe_scope": "taxonomy_dir_all_selected_software",
        "round0_feature_map": str(round0_feature_map_path),
        "discovered_profile_files": loaded.discovered_files,
        "loaded_profiles_through_round": len(cumulative_records),
        "current_round": serializable_snapshot(
            current, taxonomy_category_total, taxonomy_operation_total
        ),
        "cumulative": serializable_snapshot(
            cumulative, taxonomy_category_total, taxonomy_operation_total
        ),
        "dimension_source_to_evolved": comparison,
        "source_round_comparison": source_comparison,
        "round0_feature_comparison": round0_feature_comparison_data,
        "trend": trend,
        "data_quality": {
            "loader_schema_issue_count": len(issues),
            "loader_schema_issues": issues,
            "taxonomy_alignment": {
                "reported_unique_categories": len(cumulative["feature_categories"]),
                "matched_unique_categories": len(cumulative["matched_feature_categories"]),
                "unmatched_unique_categories": len(cumulative["unmatched_feature_categories"]),
                "reported_unique_operations": len(cumulative["feature_operations"]),
                "matched_unique_operations": len(cumulative["matched_feature_operations"]),
                "unmatched_unique_operations": len(cumulative["unmatched_feature_operations"]),
            },
            "source_comparability_missing_by_dimension": {
                dimension: comparison[dimension]["missing_source_comparisons"]
                for dimension in DIMENSIONS
            },
        },
        "interpretation": {
            "profiles_measure": "task demand and required exposure",
            "profiles_do_not_measure": "evaluated agent ability",
            "ability_requirement": "valid verifier-backed rollout observations",
        },
    }

    summary_path = output_dir / "coverage_summary.json"
    feature_path = output_dir / "feature_coverage.csv"
    capability_path = output_dir / "capability_coverage.csv"
    report_path = output_dir / "coverage_report.md"
    summary_path.write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n")
    write_feature_csv(
        feature_path,
        selected_records,
        cumulative_records,
        previous_records,
        args.taxonomy_dir,
    )
    write_capability_csv(capability_path, selected_records, cumulative_records)
    write_markdown(
        report_path,
        args.agent or task_root.name,
        args.round,
        task_root,
        current,
        cumulative,
        trend,
        comparison,
        source_comparison,
        round0_feature_comparison_data,
        taxonomy_category_total,
        taxonomy_operation_total,
        issues,
    )

    print("Diagnostic task-demand coverage complete")
    print(f"  Agent: {args.agent or task_root.name}")
    print(f"  Round: {args.round}")
    print(f"  Tasks: {len(selected_records)} current / {len(cumulative_records)} cumulative")
    print(
        "  Features: "
        f"{len(cumulative['matched_feature_categories'])}/{taxonomy_category_total} categories, "
        f"{len(cumulative['matched_feature_operations'])}/{taxonomy_operation_total} operations"
    )
    print(f"  Primary cells: {len(cumulative['primary_cells'])}/{len(DIMENSIONS) * 5}")
    print(f"  Report: {report_path}")
    print(f"  Summary: {summary_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
