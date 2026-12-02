#!/usr/bin/env python3
"""Atomic per-round coverage registry for benchmark evolution."""

from __future__ import annotations

import argparse
import copy
import fcntl
import hashlib
import json
import os
import tempfile
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

try:
    import yaml
except ImportError:  # pragma: no cover
    yaml = None


SCHEMA_VERSION = "benchmark_coverage_registry.v1"
POLICY_VERSION = "benchmark-objectives-v3"
CAPABILITY_DIMENSIONS = (
    "scale_consistency",
    "precision_control",
    "target_grounding",
    "state_dependent_reasoning",
    "procedure_following",
    "feature_integration",
    "verification_and_control",
)


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def normalize_round(value: str) -> str:
    text = str(value).strip().lower()
    if text.isdigit():
        text = f"e{text}"
    if not text.startswith("e") or not text[1:].isdigit():
        raise ValueError(f"invalid round: {value!r}")
    return text


def canonical_cell(surface: str, cell: dict[str, Any]) -> dict[str, Any]:
    surface = str(surface).strip().lower()
    if surface == "feature":
        value = {
            "software": str(cell.get("software") or "").strip(),
            "category": str(cell.get("category") or "").strip(),
            "operation": str(cell.get("operation") or "").strip(),
        }
        if not all(value.values()):
            raise ValueError("feature cell requires software, category, and operation")
        return value
    if surface == "capability":
        dimension = str(cell.get("dimension") or "").strip()
        intensity = cell.get("intensity")
        if dimension not in CAPABILITY_DIMENSIONS:
            raise ValueError(f"invalid capability dimension: {dimension!r}")
        if not isinstance(intensity, int) or isinstance(intensity, bool) or not 1 <= intensity <= 5:
            raise ValueError("capability intensity must be an integer from 1 to 5")
        return {"dimension": dimension, "intensity": intensity}
    raise ValueError(f"invalid coverage surface: {surface!r}")


def cell_key(surface: str, cell: dict[str, Any]) -> str:
    value = canonical_cell(surface, cell)
    payload = json.dumps([surface, value], ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return f"{surface}:{hashlib.sha256(payload.encode()).hexdigest()}"


def _registry_digest(value: dict[str, Any]) -> str:
    payload = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode()).hexdigest()


def _summary(value: dict[str, Any]) -> dict[str, int]:
    current_round = value["round"]
    committed = value.get("committed_cells") or []
    return {
        "feature_total": sum(row.get("surface") == "feature" for row in committed),
        "capability_total": sum(row.get("surface") == "capability" for row in committed),
        "round_feature_additions": sum(
            row.get("surface") == "feature" and row.get("first_seen_round") == current_round
            for row in committed
        ),
        "round_capability_additions": sum(
            row.get("surface") == "capability" and row.get("first_seen_round") == current_round
            for row in committed
        ),
        "active_claims": len(value.get("active_claims") or []),
    }


def _refresh(value: dict[str, Any]) -> None:
    value["committed_cells"] = sorted(
        value.get("committed_cells") or [], key=lambda row: row["cell_key"]
    )
    value["active_claims"] = sorted(
        value.get("active_claims") or [], key=lambda row: row["claim_id"]
    )
    value["summary"] = _summary(value)
    value["updated_at"] = utc_now()


def _validate_registry(value: dict[str, Any]) -> None:
    if value.get("schema_version") != SCHEMA_VERSION:
        raise ValueError(f"unsupported coverage registry schema: {value.get('schema_version')!r}")
    normalize_round(value.get("round"))
    seen = set()
    for row in value.get("committed_cells") or []:
        expected = cell_key(row.get("surface"), row.get("cell") or {})
        if row.get("cell_key") != expected:
            raise ValueError(f"invalid committed cell key: {row.get('cell_key')!r}")
        if expected in seen:
            raise ValueError(f"duplicate committed cell: {expected}")
        seen.add(expected)
    claim_ids = set()
    claimed_keys = set()
    for row in value.get("active_claims") or []:
        expected = cell_key(row.get("surface"), row.get("cell") or {})
        if row.get("cell_key") != expected:
            raise ValueError(f"invalid claim cell key: {row.get('cell_key')!r}")
        if row.get("claim_id") in claim_ids or expected in claimed_keys:
            raise ValueError("duplicate active coverage claim")
        claim_ids.add(row.get("claim_id"))
        claimed_keys.add(expected)


def read_registry(path: str | Path) -> dict[str, Any]:
    value = json.loads(Path(path).read_text())
    if not isinstance(value, dict):
        raise ValueError("coverage registry must contain a JSON object")
    _validate_registry(value)
    return value


def _atomic_write(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    _refresh(value)
    _validate_registry(value)
    payload = json.dumps(value, indent=2, ensure_ascii=False) + "\n"
    fd, temp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        os.fchmod(fd, 0o644)
        with os.fdopen(fd, "w") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_name, path)
        directory_fd = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
    finally:
        if os.path.exists(temp_name):
            os.unlink(temp_name)


@contextmanager
def locked_registry(path: str | Path) -> Iterator[tuple[Path, dict[str, Any]]]:
    registry_path = Path(path)
    lock_path = registry_path.with_name(f".{registry_path.name}.lock")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("a+") as lock_handle:
        fcntl.flock(lock_handle.fileno(), fcntl.LOCK_EX)
        try:
            yield registry_path, read_registry(registry_path)
        finally:
            fcntl.flock(lock_handle.fileno(), fcntl.LOCK_UN)


def new_registry(
    round_name: str,
    *,
    parent_registry: str | Path | None = None,
    source: dict[str, Any] | None = None,
) -> dict[str, Any]:
    round_name = normalize_round(round_name)
    parent = read_registry(parent_registry) if parent_registry else None
    now = utc_now()
    value = {
        "schema_version": SCHEMA_VERSION,
        "policy_version": POLICY_VERSION,
        "round": round_name,
        "parent": (
            {
                "round": parent["round"],
                "registry_path": str(parent_registry),
                "registry_sha256": _registry_digest(parent),
            }
            if parent
            else None
        ),
        "source": source or {"mode": "runner"},
        "committed_cells": copy.deepcopy(parent.get("committed_cells") or []) if parent else [],
        "active_claims": [],
        "metrics": {
            "claims_created": 0,
            "claim_conflicts": 0,
            "claims_committed": 0,
            "claims_released": 0,
            "claims_expired": 0,
        },
        "created_at": now,
        "updated_at": now,
        "summary": {},
    }
    _refresh(value)
    return value


def initialize_registry(
    path: str | Path,
    round_name: str,
    *,
    parent_registry: str | Path | None = None,
    source: dict[str, Any] | None = None,
    overwrite: bool = False,
) -> dict[str, Any]:
    path = Path(path)
    lock_path = path.with_name(f".{path.name}.lock")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("a+") as lock_handle:
        fcntl.flock(lock_handle.fileno(), fcntl.LOCK_EX)
        if path.exists() and not overwrite:
            value = read_registry(path)
            if value["round"] != normalize_round(round_name):
                raise ValueError(f"registry round {value['round']} does not match {round_name}")
            return value
        value = new_registry(round_name, parent_registry=parent_registry, source=source)
        _atomic_write(path, value)
        return value


def _expire_claims(value: dict[str, Any], now_epoch: float | None = None) -> int:
    now_epoch = time.time() if now_epoch is None else now_epoch
    active = value.get("active_claims") or []
    retained = [row for row in active if float(row.get("expires_at_epoch") or 0) > now_epoch]
    expired = len(active) - len(retained)
    if expired:
        value["active_claims"] = retained
        value["metrics"]["claims_expired"] += expired
    return expired


def claim_cell(
    path: str | Path,
    *,
    task_id: str,
    evol_id: str,
    surface: str,
    cell: dict[str, Any],
    ttl_seconds: int = 7200,
) -> dict[str, Any]:
    if ttl_seconds <= 0:
        raise ValueError("claim ttl must be positive")
    surface = str(surface).strip().lower()
    normalized = canonical_cell(surface, cell)
    key = cell_key(surface, normalized)
    with locked_registry(path) as (registry_path, value):
        _expire_claims(value)
        committed = next(
            (row for row in value["committed_cells"] if row["cell_key"] == key), None
        )
        if committed:
            value["metrics"]["claim_conflicts"] += 1
            _atomic_write(registry_path, value)
            return {"ok": False, "status": "already_committed", "cell_key": key}
        existing = next(
            (row for row in value["active_claims"] if row["cell_key"] == key), None
        )
        if existing:
            if existing["task_id"] == task_id and existing["evol_id"] == evol_id:
                existing["expires_at_epoch"] = time.time() + ttl_seconds
                existing["expires_at"] = datetime.fromtimestamp(
                    existing["expires_at_epoch"], timezone.utc
                ).isoformat(timespec="seconds")
                _atomic_write(registry_path, value)
                return {"ok": True, "status": "already_claimed_by_task", "claim": existing}
            value["metrics"]["claim_conflicts"] += 1
            _atomic_write(registry_path, value)
            return {
                "ok": False,
                "status": "claimed_by_other_task",
                "cell_key": key,
                "owner_task_id": existing["task_id"],
            }
        now_epoch = time.time()
        claim = {
            "claim_id": str(uuid.uuid4()),
            "cell_key": key,
            "surface": surface,
            "cell": normalized,
            "task_id": task_id,
            "evol_id": evol_id,
            "claimed_at": utc_now(),
            "expires_at_epoch": now_epoch + ttl_seconds,
            "expires_at": datetime.fromtimestamp(now_epoch + ttl_seconds, timezone.utc).isoformat(
                timespec="seconds"
            ),
        }
        value["active_claims"].append(claim)
        value["metrics"]["claims_created"] += 1
        _atomic_write(registry_path, value)
        return {"ok": True, "status": "claimed", "claim": claim}


def release_claims(
    path: str | Path,
    *,
    task_id: str | None = None,
    claim_id: str | None = None,
    reason: str = "released",
) -> dict[str, Any]:
    if not task_id and not claim_id:
        raise ValueError("release requires task_id or claim_id")
    with locked_registry(path) as (registry_path, value):
        _expire_claims(value)
        removed = [
            row
            for row in value["active_claims"]
            if (claim_id and row["claim_id"] == claim_id)
            or (task_id and row["task_id"] == task_id)
        ]
        removed_ids = {row["claim_id"] for row in removed}
        value["active_claims"] = [
            row for row in value["active_claims"] if row["claim_id"] not in removed_ids
        ]
        value["metrics"]["claims_released"] += len(removed)
        if removed:
            value["last_release"] = {
                "claim_ids": sorted(removed_ids),
                "reason": reason,
                "released_at": utc_now(),
            }
        _atomic_write(registry_path, value)
        return {"ok": True, "released": len(removed), "claim_ids": sorted(removed_ids)}


def cleanup_expired_claims(path: str | Path) -> int:
    with locked_registry(path) as (registry_path, value):
        expired = _expire_claims(value)
        if expired:
            _atomic_write(registry_path, value)
        return expired


def claim_is_active(
    path: str | Path,
    *,
    claim_id: str,
    task_id: str,
    evol_id: str,
    surface: str,
    cell: dict[str, Any],
) -> tuple[bool, str]:
    value = read_registry(path)
    key = cell_key(surface, cell)
    row = next(
        (item for item in value.get("active_claims") or [] if item["claim_id"] == claim_id), None
    )
    if not row:
        return False, "claim is not active"
    if float(row.get("expires_at_epoch") or 0) <= time.time():
        return False, "claim has expired"
    if row["task_id"] != task_id or row["evol_id"] != evol_id:
        return False, "claim belongs to another task"
    if row["cell_key"] != key:
        return False, "claim cell does not match output"
    return True, "active"


def _add_committed_cell(
    value: dict[str, Any],
    *,
    surface: str,
    cell: dict[str, Any],
    round_name: str,
    task_id: str,
    evol_id: str,
    artifact_dir: str,
    committed_at: str | None = None,
) -> tuple[dict[str, Any], bool]:
    normalized = canonical_cell(surface, cell)
    key = cell_key(surface, normalized)
    existing = next(
        (row for row in value["committed_cells"] if row["cell_key"] == key), None
    )
    evidence = {
        "task_id": task_id,
        "evol_id": evol_id,
        "artifact_dir": artifact_dir,
    }
    if existing:
        if evidence not in existing.setdefault("evidence", []):
            existing["evidence"].append(evidence)
        return existing, False
    row = {
        "cell_key": key,
        "surface": surface,
        "cell": normalized,
        "first_seen_round": normalize_round(round_name),
        "first_seen_task_id": task_id,
        "committed_at": committed_at or utc_now(),
        "evidence": [evidence],
    }
    value["committed_cells"].append(row)
    return row, True


def commit_claim(
    path: str | Path,
    *,
    claim_id: str,
    task_id: str,
    evol_id: str,
    artifact_dir: str,
) -> dict[str, Any]:
    with locked_registry(path) as (registry_path, value):
        claim = next(
            (row for row in value["active_claims"] if row["claim_id"] == claim_id), None
        )
        if not claim:
            return {"ok": False, "status": "claim_not_found"}
        if claim["task_id"] != task_id or claim["evol_id"] != evol_id:
            return {"ok": False, "status": "claim_owner_mismatch"}
        row, added = _add_committed_cell(
            value,
            surface=claim["surface"],
            cell=claim["cell"],
            round_name=value["round"],
            task_id=task_id,
            evol_id=evol_id,
            artifact_dir=artifact_dir,
        )
        value["active_claims"] = [
            item for item in value["active_claims"] if item["claim_id"] != claim_id
        ]
        value["metrics"]["claims_committed"] += 1
        _atomic_write(registry_path, value)
        return {"ok": True, "status": "committed", "added": added, "record": row}


def coverage_sets(value: dict[str, Any], *, include_claims: bool = True) -> tuple[set, set]:
    feature: set[tuple[str, str, str]] = set()
    capability: set[tuple[str, int]] = set()
    rows = list(value.get("committed_cells") or [])
    if include_claims:
        rows += [
            row
            for row in value.get("active_claims") or []
            if float(row.get("expires_at_epoch") or 0) > time.time()
        ]
    for row in rows:
        cell = row.get("cell") or {}
        if row.get("surface") == "feature":
            feature.add((cell["software"], cell["category"], cell["operation"]))
        elif row.get("surface") == "capability":
            capability.add((cell["dimension"], int(cell["intensity"])))
    return feature, capability


def _first_dict(*values: Any) -> dict[str, Any]:
    for value in values:
        if isinstance(value, dict) and value:
            return value
    return {}


def _first_list(*values: Any) -> list[Any]:
    for value in values:
        if isinstance(value, list) and value:
            return value
    return []


def _diagnostic_scores(scores: dict[str, Any]) -> dict[str, int]:
    def score(*keys: str) -> int:
        values = [scores.get(key) for key in keys]
        numeric = [value for value in values if isinstance(value, (int, float)) and not isinstance(value, bool)]
        return max(0, min(5, int(round(max(numeric, default=0)))))

    if any(key in scores for key in CAPABILITY_DIMENSIONS):
        return {dimension: score(dimension) for dimension in CAPABILITY_DIMENSIONS}
    return {
        "scale_consistency": score("repetition_scale"),
        "precision_control": score("value_precision"),
        "target_grounding": score("target_disambiguation"),
        "feature_integration": score("cross_feature_integration"),
    }


def _taxonomy_operation_map(software: str, taxonomy_dir: str | Path | None) -> dict[str, list[str]]:
    if not software or not taxonomy_dir or yaml is None:
        return {}
    path = Path(taxonomy_dir) / f"{software}.yaml"
    if not path.is_file():
        return {}
    value = yaml.safe_load(path.read_text()) or {}
    result: dict[str, list[str]] = {}
    for category, category_value in value.items():
        if not isinstance(category_value, dict):
            continue
        for subcategory, subcategory_value in (category_value.get("subcategories") or {}).items():
            if not isinstance(subcategory_value, dict):
                continue
            canonical_category = f"{category}/{subcategory}"
            for operation in subcategory_value.get("operations") or []:
                if isinstance(operation, str) and operation.strip():
                    result.setdefault(operation.strip(), []).append(canonical_category)
    return result


def extract_artifact_coverage(
    artifact_dir: str | Path,
    view: str,
    *,
    taxonomy_dir: str | Path | None = ".agents/skills/benchmark-evolver/taxonomies",
) -> dict[str, Any]:
    artifact_dir = Path(artifact_dir)
    card = json.loads((artifact_dir / "task_card.json").read_text())
    evolved = json.loads((artifact_dir / "evolved_task.json").read_text())
    profile = json.loads((artifact_dir / "capability_profile.json").read_text())
    card_taxonomy_value = card.get("taxonomy_coverage")
    card_taxonomy = _first_dict(card_taxonomy_value)
    profile_taxonomy = _first_dict(profile.get("taxonomy_coverage"))
    evolved_taxonomy = _first_dict(evolved.get("taxonomy_coverage"))
    taxonomy_file = str(
        card_taxonomy.get("taxonomy_file")
        or profile_taxonomy.get("taxonomy_file")
        or evolved_taxonomy.get("taxonomy_file")
        or ""
    )
    software = str(
        card.get("software")
        or evolved.get("snapshot")
        or profile.get("software")
        or Path(taxonomy_file).stem
        or ""
    ).strip()
    evolved_capability_profile = _first_dict(evolved.get("capability_profile"))
    capability = _first_dict(
        evolved.get("capability_coverage"), evolved_capability_profile
    )
    scores_block = _first_dict(profile.get("scores"))
    if view == "source":
        feature_rows = _first_list(
            card.get("source_taxonomy_coverage"),
            card_taxonomy_value if isinstance(card_taxonomy_value, list) else None,
            card_taxonomy.get("source_covered"),
            card_taxonomy.get("source_cells"),
            profile_taxonomy.get("source_covered"),
            profile_taxonomy.get("source_cells"),
            evolved_taxonomy.get("source_covered"),
            evolved_taxonomy.get("source_cells"),
        )
        capability_rows = _first_list(
            card.get("source_capability_coverage"), capability.get("source_cells")
        )
        scores = _first_dict(
            card.get("original_capability_scores"),
            profile.get("source"),
            profile.get("original"),
            profile.get("source_scores"),
            profile.get("original_scores"),
            profile.get("source_dimension_scores"),
            profile.get("source_profile"),
            scores_block.get("source"),
            scores_block.get("original"),
            evolved_capability_profile.get("source"),
        )
        task_id = str(card.get("source_task_id") or profile.get("source_task_id") or artifact_dir.name)
    elif view == "evolved":
        feature_rows = _first_list(
            card.get("evolved_taxonomy_coverage"),
            card_taxonomy_value if isinstance(card_taxonomy_value, list) else None,
            card_taxonomy.get("evolved_covered"),
            card_taxonomy.get("evolved_cells"),
            card_taxonomy.get("covered"),
            profile_taxonomy.get("evolved_covered"),
            profile_taxonomy.get("evolved_cells"),
            profile_taxonomy.get("covered"),
            evolved_taxonomy.get("evolved_covered"),
            evolved_taxonomy.get("evolved_cells"),
            evolved_taxonomy.get("covered"),
        )
        capability_rows = _first_list(
            card.get("evolved_capability_coverage"), capability.get("evolved_cells")
        )
        scores = _first_dict(
            card.get("evolved_capability_scores"),
            profile.get("evolved"),
            profile.get("dimension_scores"),
            profile.get("evolved_scores"),
            profile.get("evolved_dimension_scores"),
            profile.get("evolved_profile"),
            scores_block.get("evolved"),
            evolved_capability_profile.get("evolved"),
        )
        task_id = str(card.get("evolved_task_id") or profile.get("evolved_task_id") or artifact_dir.name)
    else:
        raise ValueError("view must be source or evolved")
    cells = []
    normalization = []
    operation_map = _taxonomy_operation_map(software, taxonomy_dir)
    for row in feature_rows:
        if not software:
            continue
        if isinstance(row, str):
            raw_operation = row.strip()
            matches = [operation for operation in operation_map if raw_operation.endswith(operation)]
            operation = matches[0] if len(matches) == 1 else raw_operation
            category = ""
        elif isinstance(row, dict):
            operation = str(row.get("operation") or "").strip()
            category = str(row.get("category") or "").strip()
        else:
            continue
        canonical_categories = operation_map.get(operation) or []
        if len(canonical_categories) == 1:
            canonical_category = canonical_categories[0]
            if category != canonical_category:
                normalization.append(
                    {
                        "operation": operation,
                        "original_category": category or None,
                        "canonical_category": canonical_category,
                    }
                )
            category = canonical_category
        try:
            cells.append(
                (
                    "feature",
                    canonical_cell(
                        "feature",
                        {"software": software, "category": category, "operation": operation},
                    ),
                )
            )
        except ValueError:
            continue
    for row in capability_rows:
        if not isinstance(row, dict):
            continue
        try:
            cells.append(("capability", canonical_cell("capability", row)))
        except ValueError:
            continue
    for dimension, intensity in _diagnostic_scores(scores).items():
        if intensity > 0:
            cells.append(("capability", {"dimension": dimension, "intensity": intensity}))
    unique = {(surface, cell_key(surface, cell)): cell for surface, cell in cells}
    return {
        "task_id": task_id,
        "evol_id": str(card.get("evolved_task_id") or artifact_dir.name),
        "cells": [(surface, cell) for (surface, _), cell in sorted(unique.items())],
        "normalization": normalization,
    }


def rebuild_registry(
    registry_path: str | Path,
    *,
    round_name: str,
    task_root: str | Path,
    view: str,
    parent_registry: str | Path | None = None,
    taxonomy_dir: str | Path | None = ".agents/skills/benchmark-evolver/taxonomies",
    overwrite: bool = False,
) -> dict[str, Any]:
    task_root = Path(task_root)
    value = initialize_registry(
        registry_path,
        round_name,
        parent_registry=parent_registry,
        source={"mode": "rebuild_from_artifacts", "task_root": str(task_root), "view": view},
        overwrite=overwrite,
    )
    with locked_registry(registry_path) as (path, value):
        artifact_count = 0
        skipped = []
        normalization = []
        for artifact_dir in sorted(task_root.iterdir() if task_root.is_dir() else []):
            if not artifact_dir.is_dir() or artifact_dir.name.startswith("_"):
                continue
            try:
                extracted = extract_artifact_coverage(
                    artifact_dir, view, taxonomy_dir=taxonomy_dir
                )
            except (OSError, ValueError, json.JSONDecodeError) as exc:
                skipped.append({"artifact_dir": str(artifact_dir), "reason": str(exc)})
                continue
            artifact_count += 1
            normalization.extend(
                {"artifact_dir": str(artifact_dir), **row}
                for row in extracted.get("normalization") or []
            )
            for surface, cell in extracted["cells"]:
                _add_committed_cell(
                    value,
                    surface=surface,
                    cell=cell,
                    round_name=round_name,
                    task_id=extracted["task_id"],
                    evol_id=extracted["evol_id"],
                    artifact_dir=str(artifact_dir),
                )
        value["rebuild"] = {
            "artifact_count": artifact_count,
            "skipped_count": len(skipped),
            "skipped": skipped,
            "normalization_count": len(normalization),
            "normalization": normalization,
            "finished_at": utc_now(),
        }
        _atomic_write(path, value)
    return read_registry(registry_path)


def _cell_from_args(args: argparse.Namespace) -> dict[str, Any]:
    if args.surface == "feature":
        return {"software": args.software, "category": args.category, "operation": args.operation}
    return {"dimension": args.dimension, "intensity": args.intensity}


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    init = sub.add_parser("init")
    init.add_argument("--registry", required=True)
    init.add_argument("--round", required=True)
    init.add_argument("--parent")
    init.add_argument("--overwrite", action="store_true")
    show = sub.add_parser("show")
    show.add_argument("--registry", required=True)
    claim = sub.add_parser("claim")
    claim.add_argument("--registry", required=True)
    claim.add_argument("--task-id", required=True)
    claim.add_argument("--evol-id", required=True)
    claim.add_argument("--surface", choices=("feature", "capability"), required=True)
    claim.add_argument("--software")
    claim.add_argument("--category")
    claim.add_argument("--operation")
    claim.add_argument("--dimension", choices=CAPABILITY_DIMENSIONS)
    claim.add_argument("--intensity", type=int)
    claim.add_argument("--ttl", type=int, default=7200)
    release = sub.add_parser("release")
    release.add_argument("--registry", required=True)
    release.add_argument("--task-id")
    release.add_argument("--claim-id")
    release.add_argument("--reason", default="released")
    commit = sub.add_parser("commit")
    commit.add_argument("--registry", required=True)
    commit.add_argument("--claim-id", required=True)
    commit.add_argument("--task-id", required=True)
    commit.add_argument("--evol-id", required=True)
    commit.add_argument("--artifact-dir", required=True)
    rebuild = sub.add_parser("rebuild")
    rebuild.add_argument("--registry", required=True)
    rebuild.add_argument("--round", required=True)
    rebuild.add_argument("--task-root", required=True)
    rebuild.add_argument("--view", choices=("source", "evolved"), required=True)
    rebuild.add_argument("--parent")
    rebuild.add_argument(
        "--taxonomy-dir",
        default=".agents/skills/benchmark-evolver/taxonomies",
    )
    rebuild.add_argument("--overwrite", action="store_true")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    if args.command == "init":
        result = initialize_registry(
            args.registry, args.round, parent_registry=args.parent, overwrite=args.overwrite
        )
    elif args.command == "show":
        result = read_registry(args.registry)
    elif args.command == "claim":
        result = claim_cell(
            args.registry,
            task_id=args.task_id,
            evol_id=args.evol_id,
            surface=args.surface,
            cell=_cell_from_args(args),
            ttl_seconds=args.ttl,
        )
    elif args.command == "release":
        result = release_claims(
            args.registry, task_id=args.task_id, claim_id=args.claim_id, reason=args.reason
        )
    elif args.command == "commit":
        result = commit_claim(
            args.registry,
            claim_id=args.claim_id,
            task_id=args.task_id,
            evol_id=args.evol_id,
            artifact_dir=args.artifact_dir,
        )
    elif args.command == "rebuild":
        result = rebuild_registry(
            args.registry,
            round_name=args.round,
            task_root=args.task_root,
            view=args.view,
            parent_registry=args.parent,
            taxonomy_dir=args.taxonomy_dir,
            overwrite=args.overwrite,
        )
    else:  # pragma: no cover
        raise AssertionError(args.command)
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0 if result.get("ok", True) else 1


if __name__ == "__main__":
    raise SystemExit(main())
