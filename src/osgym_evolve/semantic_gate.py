"""Independent, structured semantic non-regression checks.

The gate intentionally ignores self-declared ``difficulty_growth`` and
``difficulty_non_regression`` booleans. It compares measurable source and
evolved obligations, their verifier bindings, and numeric demand factors.
Artifacts without structured obligations are inconclusive in strict mode.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any


STRENGTH_FIELDS = (
    "target_count",
    "distinct_value_count",
    "precision_digits",
    "dependency_depth",
    "state_reads",
    "invariant_count",
)


@dataclass
class SemanticGateResult:
    status: str
    passed: bool
    errors: list[str]
    warnings: list[str]
    preserved_obligations: list[str]
    added_obligations: list[str]
    independent_growth_evidence: list[str]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _obligations(task: dict[str, Any]) -> list[dict[str, Any]]:
    rows = task.get("measurable_obligations")
    if rows is None:
        rows = (task.get("semantic_contract") or {}).get("obligations")
    return [row for row in (rows or []) if isinstance(row, dict)]


def _validate_obligation(row: dict[str, Any], where: str) -> list[str]:
    errors = []
    for field in ("id", "lineage_key", "operation", "target_type", "verifier_key"):
        if not str(row.get(field) or "").strip():
            errors.append(f"{where}: obligation missing {field}")
    strength = row.get("strength") or {}
    if not isinstance(strength, dict):
        errors.append(f"{where}: strength must be an object")
    else:
        for field, value in strength.items():
            if field not in STRENGTH_FIELDS:
                errors.append(f"{where}: unknown strength field {field}")
            elif not isinstance(value, (int, float)) or isinstance(value, bool) or value < 0:
                errors.append(f"{where}: strength.{field} must be non-negative")
    return errors


def _verifier_keys(task: dict[str, Any]) -> set[str]:
    keys: set[str] = set()
    for row in (task.get("evaluator") or {}).get("requirements") or []:
        if isinstance(row, str):
            keys.add(row.strip())
        elif isinstance(row, dict):
            value = row.get("verifier_key") or row.get("id")
            if value:
                keys.add(str(value).strip())
    return keys


def _coverage_delta_count(task: dict[str, Any]) -> int:
    feature = (task.get("taxonomy_coverage") or {}).get("coverage_delta") or []
    capability = (task.get("capability_coverage") or {}).get("coverage_delta") or []
    return len(feature) + len(capability)


def compare_semantics(source: dict[str, Any], evolved: dict[str, Any]) -> SemanticGateResult:
    source_rows = _obligations(source)
    evolved_rows = _obligations(evolved)
    errors: list[str] = []
    warnings: list[str] = []
    preserved: list[str] = []
    added: list[str] = []
    growth: list[str] = []
    if not source_rows or not evolved_rows:
        return SemanticGateResult(
            status="inconclusive",
            passed=False,
            errors=["structured measurable_obligations are required on source and evolved tasks"],
            warnings=[],
            preserved_obligations=[],
            added_obligations=[],
            independent_growth_evidence=[],
        )

    for index, row in enumerate(source_rows):
        errors.extend(_validate_obligation(row, f"source[{index}]"))
    for index, row in enumerate(evolved_rows):
        errors.extend(_validate_obligation(row, f"evolved[{index}]"))
    if errors:
        return SemanticGateResult("fail", False, errors, warnings, preserved, added, growth)

    evolved_by_lineage = {str(row["lineage_key"]): row for row in evolved_rows}
    source_lineages = {str(row["lineage_key"]) for row in source_rows}
    verifier_keys = _verifier_keys(evolved)
    for source_row in source_rows:
        lineage = str(source_row["lineage_key"])
        target = evolved_by_lineage.get(lineage)
        if target is None:
            errors.append(f"removed source obligation without a comparable replacement: {lineage}")
            continue
        if target["operation"] != source_row["operation"]:
            errors.append(
                f"easier-operation substitution or semantic drift for {lineage}: "
                f"{source_row['operation']!r} -> {target['operation']!r}"
            )
        if target["target_type"] != source_row["target_type"]:
            errors.append(
                f"target type changed for {lineage}: "
                f"{source_row['target_type']!r} -> {target['target_type']!r}"
            )
        if str(target["verifier_key"]) not in verifier_keys:
            errors.append(f"evolved obligation {lineage} has no executable verifier requirement")
        source_strength = source_row.get("strength") or {}
        evolved_strength = target.get("strength") or {}
        for field in STRENGTH_FIELDS:
            before = float(source_strength.get(field, 0))
            after = float(evolved_strength.get(field, 0))
            if after < before:
                errors.append(f"material demand regression for {lineage}.{field}: {before:g} -> {after:g}")
            elif after > before:
                growth.append(f"{lineage}.{field}: {before:g} -> {after:g}")
        preserved.append(lineage)

    for row in evolved_rows:
        lineage = str(row["lineage_key"])
        if lineage in source_lineages:
            continue
        added.append(lineage)
        if str(row["verifier_key"]) not in verifier_keys:
            errors.append(f"added obligation {lineage} has no executable verifier requirement")
        else:
            growth.append(f"new independently verifiable obligation: {lineage}")

    gate = evolved.get("benchmark_gate") or {}
    mode = str(gate.get("growth_mode") or "")
    coverage_count = _coverage_delta_count(evolved)
    if mode in {"difficulty", "combined", "transfer_and_escalation"} and not any(
        not item.startswith("new independently") for item in growth
    ):
        errors.append("difficulty mode has no independent strength increase")
    if mode in {"coverage", "combined"}:
        if not added:
            errors.append("coverage mode adds no measurable obligation")
        if coverage_count == 0:
            errors.append("coverage mode has no exact feature/capability coverage delta")
    if mode == "transfer_and_escalation":
        transfer = gate.get("transfer_mapping") or {}
        if not all(str(transfer.get(key) or "").strip() for key in (
            "underlying_capability", "source_context", "evolved_context", "escalation"
        )):
            errors.append("transfer lacks an explicit escalation mapping")

    if not growth:
        errors.append(
            "filename/value-only restatement or horizontal transfer: no independent difficulty or coverage growth"
        )
    return SemanticGateResult(
        status="pass" if not errors else "fail",
        passed=not errors,
        errors=errors,
        warnings=warnings,
        preserved_obligations=sorted(preserved),
        added_obligations=sorted(added),
        independent_growth_evidence=sorted(growth),
    )
