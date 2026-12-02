"""Small atomic coverage registry for benchmark evolution rounds."""

from __future__ import annotations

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

from .capability_schema import DIMENSIONS
from .io_utils import normalize_round, read_object


SCHEMA_VERSION = "benchmark_coverage_registry.v1"
POLICY_VERSION = "benchmark-objectives-v3"


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def canonical_cell(surface: str, cell: dict[str, Any]) -> dict[str, Any]:
    surface = str(surface).strip().lower()
    if surface == "feature":
        result = {
            "software": str(cell.get("software") or "").strip(),
            "category": str(cell.get("category") or "").strip(),
            "operation": str(cell.get("operation") or "").strip(),
        }
        if not all(result.values()):
            raise ValueError("feature cell requires software, category, and operation")
        return result
    if surface == "capability":
        dimension = str(cell.get("dimension") or "").strip()
        intensity = cell.get("intensity")
        if dimension not in DIMENSIONS:
            raise ValueError(f"invalid capability dimension: {dimension!r}")
        if not isinstance(intensity, int) or isinstance(intensity, bool) or not 1 <= intensity <= 5:
            raise ValueError("capability intensity must be an integer from 1 to 5")
        return {"dimension": dimension, "intensity": intensity}
    raise ValueError(f"invalid coverage surface: {surface!r}")


def cell_key(surface: str, cell: dict[str, Any]) -> str:
    canonical = canonical_cell(surface, cell)
    payload = json.dumps([surface, canonical], sort_keys=True, separators=(",", ":"))
    return f"{surface}:{hashlib.sha256(payload.encode()).hexdigest()}"


def _summary(value: dict[str, Any]) -> dict[str, int]:
    current = value["round"]
    committed = value.get("committed_cells") or []
    return {
        "feature_total": sum(row["surface"] == "feature" for row in committed),
        "capability_total": sum(row["surface"] == "capability" for row in committed),
        "round_feature_additions": sum(
            row["surface"] == "feature" and row["first_seen_round"] == current
            for row in committed
        ),
        "round_capability_additions": sum(
            row["surface"] == "capability" and row["first_seen_round"] == current
            for row in committed
        ),
        "active_claims": len(value.get("active_claims") or []),
    }


def _refresh(value: dict[str, Any]) -> None:
    value["committed_cells"] = sorted(value.get("committed_cells") or [], key=lambda x: x["cell_key"])
    value["active_claims"] = sorted(value.get("active_claims") or [], key=lambda x: x["claim_id"])
    value["summary"] = _summary(value)
    value["updated_at"] = utc_now()


def new_registry(round_value: str, parent: dict[str, Any] | None = None) -> dict[str, Any]:
    round_name = normalize_round(round_value)
    inherited = []
    if parent:
        for row in parent.get("committed_cells") or []:
            inherited.append(copy.deepcopy(row))
    result = {
        "schema_version": SCHEMA_VERSION,
        "policy_version": POLICY_VERSION,
        "round": round_name,
        "parent_round": parent.get("round") if parent else None,
        "committed_cells": inherited,
        "active_claims": [],
        "created_at": utc_now(),
    }
    _refresh(result)
    return result


@contextmanager
def _locked(path: Path) -> Iterator[None]:
    lock = path.with_suffix(path.suffix + ".lock")
    lock.parent.mkdir(parents=True, exist_ok=True)
    with lock.open("a+") as handle:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def _atomic_write(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(fd, "w") as handle:
            json.dump(value, handle, indent=2, ensure_ascii=False)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(name, path)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def initialize(path: str | Path, round_value: str, parent_path: str | Path | None = None) -> dict[str, Any]:
    target = Path(path)
    with _locked(target):
        if target.exists():
            return read_object(target)
        parent = read_object(parent_path) if parent_path else None
        value = new_registry(round_value, parent)
        _atomic_write(target, value)
        return value


def read_registry(path: str | Path) -> dict[str, Any]:
    value = read_object(path)
    if value.get("schema_version") != SCHEMA_VERSION:
        raise ValueError(f"invalid coverage registry schema: {value.get('schema_version')!r}")
    return value


def cleanup_expired(value: dict[str, Any], now: float | None = None) -> int:
    now = time.time() if now is None else now
    before = len(value.get("active_claims") or [])
    value["active_claims"] = [
        row for row in value.get("active_claims") or [] if float(row.get("expires_at_epoch", 0)) > now
    ]
    return before - len(value["active_claims"])


def claim(
    path: str | Path,
    *,
    task_id: str,
    evol_id: str,
    surface: str,
    cell: dict[str, Any],
    ttl: int = 7200,
) -> dict[str, Any]:
    target = Path(path)
    canonical = canonical_cell(surface, cell)
    key = cell_key(surface, canonical)
    with _locked(target):
        value = read_registry(target)
        cleanup_expired(value)
        if any(row["cell_key"] == key for row in value.get("committed_cells") or []):
            return {"ok": False, "status": "already_committed", "cell_key": key}
        if any(row["cell_key"] == key for row in value.get("active_claims") or []):
            return {"ok": False, "status": "already_claimed", "cell_key": key}
        now = time.time()
        row = {
            "claim_id": str(uuid.uuid4()),
            "cell_key": key,
            "surface": surface,
            "cell": canonical,
            "task_id": task_id,
            "evol_id": evol_id,
            "claimed_at": utc_now(),
            "expires_at_epoch": now + ttl,
        }
        value.setdefault("active_claims", []).append(row)
        _refresh(value)
        _atomic_write(target, value)
        return {"ok": True, "status": "claimed", "claim": row}


def commit(path: str | Path, *, claim_id: str, artifact_dir: str | None = None) -> dict[str, Any]:
    target = Path(path)
    with _locked(target):
        value = read_registry(target)
        match = next((row for row in value.get("active_claims") or [] if row["claim_id"] == claim_id), None)
        if not match:
            return {"ok": False, "status": "claim_not_found"}
        value["active_claims"] = [row for row in value["active_claims"] if row["claim_id"] != claim_id]
        committed = {
            key: copy.deepcopy(match[key])
            for key in ("cell_key", "surface", "cell", "task_id", "evol_id", "claim_id")
        }
        committed.update(
            first_seen_round=value["round"],
            committed_at=utc_now(),
            artifact_dir=artifact_dir,
        )
        value.setdefault("committed_cells", []).append(committed)
        _refresh(value)
        _atomic_write(target, value)
        return {"ok": True, "status": "committed", "cell": committed}


def release(path: str | Path, *, claim_id: str, reason: str = "worker_failed") -> dict[str, Any]:
    target = Path(path)
    with _locked(target):
        value = read_registry(target)
        before = len(value.get("active_claims") or [])
        value["active_claims"] = [row for row in value.get("active_claims") or [] if row["claim_id"] != claim_id]
        removed = before - len(value["active_claims"])
        _refresh(value)
        _atomic_write(target, value)
        return {"ok": True, "status": "released" if removed else "already_absent", "reason": reason}
