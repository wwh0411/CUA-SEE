"""Cohort-to-artifact orchestration for the compact evolver."""

from __future__ import annotations

import json
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

from . import coverage
from .evidence import join_cohort, scan_shared_root
from .io_utils import evol_id, normalize_round, read_object, safe_name, write_json
from .prompt import build_correction_prompt, build_evolution_prompt
from .runtime import preflight, run_codex
from .validation import POLICY_VERSION, validate_output


def find_source_task(source_dir: Path | None, task_id: str) -> Path | None:
    if source_dir is None:
        return None
    candidates = [
        source_dir / f"{task_id}.json",
        source_dir / task_id / "evolved_task.json",
        source_dir / task_id / "source_task.json",
    ]
    for candidate in candidates:
        if candidate.is_file():
            return candidate.resolve()
    matches = list(source_dir.glob(f"**/{task_id}.json"))
    return matches[0].resolve() if len(matches) == 1 else None


def _job(row: dict[str, Any], *, target_round: str, output_root: Path, registry: Path,
         source_path: Path | None, minimum_clean_agents: int) -> dict[str, Any]:
    identifier = evol_id(row["source_task_id"], target_round)
    return {
        "schema_version": "cohort_task_job.v1",
        "evidence_policy_version": POLICY_VERSION,
        "target_round": target_round,
        "source_task_id": row["source_task_id"],
        "evol_id": identifier,
        "source_task_path": str(source_path) if source_path else None,
        "expected_agents": row["expected_agents"],
        "observed_agents": row["observed_agents"],
        "clean_agents": row["clean_agents"],
        "minimum_clean_agents": minimum_clean_agents,
        "agent_runs": row["agent_runs"],
        "runner_hints": {
            key: row[key]
            for key in (
                "episode_count", "clean_episode_count", "outcome_counts",
                "per_agent_median_score", "cohort_median_score", "median_steps",
                "instruction_consistent", "instruction_variants",
            )
        },
        "coverage_registry": str(registry),
        "output_dir": str((output_root / identifier).resolve()),
    }


def plan_run(
    *, traj_dir: str | Path, target_round: str, output_dir: str | Path,
    source_task_dir: str | Path | None = None, agents: list[str] | None = None,
    layout: str = "auto", minimum_observed_agents: int = 1,
    minimum_clean_agents: int = 1, max_steps: int = 50,
    pass_threshold: float = 0.99, fail_threshold: float = 0.01,
    task_ids: set[str] | None = None,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    target_round = normalize_round(target_round)
    agents = agents or ["kimi", "seed", "gemini"]
    observations = scan_shared_root(
        traj_dir,
        target_round=target_round,
        agents=agents,
        layout=layout,
        max_steps=max_steps,
        pass_threshold=pass_threshold,
        fail_threshold=fail_threshold,
    )
    joined = join_cohort(
        observations,
        minimum_observed_agents=minimum_observed_agents,
        minimum_clean_agents=minimum_clean_agents,
        task_ids=task_ids,
    )
    output_root = Path(output_dir).resolve()
    registry = output_root / "coverage_registry.json"
    source_root = Path(source_task_dir).resolve() if source_task_dir else None
    jobs = [
        _job(
            row,
            target_round=target_round,
            output_root=output_root,
            registry=registry,
            source_path=find_source_task(source_root, row["source_task_id"]),
            minimum_clean_agents=minimum_clean_agents,
        )
        for row in joined
    ]
    manifest = {
        "schema_version": "cohort_run_manifest.v1",
        "campaign_id": f"benchmark-evolution-{target_round}",
        "target_round": target_round,
        "expected_agents": agents,
        "agents": [
            {
                "agent_id": agent,
                "model_id": "unknown",
                "trajectory_root": str(Path(traj_dir).resolve()),
                "environment_id": "unknown",
                "evaluator_version": "unknown",
                "max_steps": max_steps,
            }
            for agent in agents
        ],
        "task_ids": [job["source_task_id"] for job in jobs],
        "runner_metadata": {
            "evidence_policy_version": POLICY_VERSION,
            "minimum_observed_agents": minimum_observed_agents,
            "minimum_clean_agents": minimum_clean_agents,
            "replicate_policy": "preserve_all",
            "output_root": str(output_root),
            "coverage_registry": str(registry),
        },
    }
    return manifest, jobs


def _valid_rejection(path: Path) -> bool:
    target = path / "rejected_task.json"
    if not target.is_file():
        return False
    try:
        value = read_object(target)
    except (OSError, ValueError, json.JSONDecodeError):
        return False
    return (
        value.get("schema_version") == "cohort_task_rejection.v2"
        and value.get("evidence_policy_version") == POLICY_VERSION
        and bool(value.get("reason"))
    )


def _settle_claim(registry: Path, output: Path, *, commit_valid: bool) -> dict[str, Any] | None:
    evolved_path = output / "evolved_task.json"
    if not evolved_path.is_file():
        return None
    try:
        evolved = read_object(evolved_path)
    except (OSError, ValueError, json.JSONDecodeError):
        return None
    claim = (evolved.get("benchmark_gate") or {}).get("coverage_registry_claim")
    if not isinstance(claim, dict) or not claim.get("claim_id"):
        return None
    if commit_valid:
        return coverage.commit(registry, claim_id=claim["claim_id"], artifact_dir=str(output))
    return coverage.release(registry, claim_id=claim["claim_id"], reason="validation_failed")


def execute_job(
    job: dict[str, Any], *, manifest_path: Path, job_path: Path,
    package_root: Path, model: str, codex_bin: str | None, timeout: int,
    strict_semantics: bool, correction_attempts: int = 1,
) -> dict[str, Any]:
    output = Path(job["output_dir"])
    output.mkdir(parents=True, exist_ok=True)
    source_path = Path(job["source_task_path"]) if job.get("source_task_path") else None
    resources = package_root / "resources" / "benchmark-evolver"
    prompt = build_evolution_prompt(
        job_path=job_path,
        manifest_path=manifest_path,
        output_dir=output,
        skill_path=resources / "SKILL.md",
        schema_path=resources / "references" / "evidence-and-output-schema.md",
        registry_path=Path(job["coverage_registry"]),
        source_task_path=source_path,
        strict_semantics=strict_semantics,
    )
    run = run_codex(
        prompt=prompt,
        workdir=package_root,
        log_path=output / "evolve.log",
        last_message_path=output / "last_message.txt",
        model=model,
        codex_bin=codex_bin,
        timeout=timeout,
    )
    source = read_object(source_path) if source_path else None
    validation = validate_output(output, source_task=source, strict_semantics=strict_semantics)
    attempts = [run.to_dict()]
    for index in range(1, correction_attempts + 1):
        if run.failed or validation.passed or _valid_rejection(output):
            break
        correction = run_codex(
            prompt=build_correction_prompt(
                output_dir=output, source_task_path=source_path, errors=validation.errors
            ),
            workdir=package_root,
            log_path=output / f"schema_correction_{index}.log",
            last_message_path=output / f"schema_correction_{index}_last_message.txt",
            model=model,
            codex_bin=codex_bin,
            timeout=timeout,
        )
        attempts.append(correction.to_dict())
        validation = validate_output(output, source_task=source, strict_semantics=strict_semantics)
    rejected = _valid_rejection(output)
    success = not run.failed and (validation.passed or rejected)
    registry_result = _settle_claim(Path(job["coverage_registry"]), output, commit_valid=success and validation.passed)
    stats = {
        "schema_version": "benchmark_evolver_stats.v1",
        "evidence_policy_version": POLICY_VERSION,
        "task_id": job["source_task_id"],
        "evol_id": job["evol_id"],
        "success": success,
        "output_status": "benchmark" if validation.passed else "rejected" if rejected else "invalid",
        "validation": validation.to_dict(),
        "coverage_registry": registry_result,
        "attempts": attempts,
        "finished_at": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    write_json(output / "stats.json", stats)
    return stats


def run_pipeline(
    *, manifest: dict[str, Any], jobs: list[dict[str, Any]], output_dir: str | Path,
    model: str, codex_bin: str | None = None, timeout: int = 2700,
    concurrency: int = 3, n: int | None = None, strict_semantics: bool = True,
    correction_attempts: int = 1,
) -> dict[str, Any]:
    package_root = Path(__file__).resolve().parents[2]
    output_root = Path(output_dir).resolve()
    registry = output_root / "coverage_registry.json"
    coverage.initialize(registry, manifest["target_round"])
    run_dir = output_root / "_runs" / safe_name(manifest["campaign_id"])
    manifest_path = run_dir / "cohort_manifest.json"
    write_json(manifest_path, manifest)
    selected = jobs[:n] if n else jobs
    job_paths: dict[str, Path] = {}
    for index, job in enumerate(selected, 1):
        path = run_dir / "jobs" / f"{index:05d}-{safe_name(job['source_task_id'])}.json"
        write_json(path, job)
        job_paths[job["source_task_id"]] = path
    auth = preflight(codex_bin)
    results = []
    with ThreadPoolExecutor(max_workers=concurrency) as executor:
        futures = {
            executor.submit(
                execute_job,
                job,
                manifest_path=manifest_path,
                job_path=job_paths[job["source_task_id"]],
                package_root=package_root,
                model=model,
                codex_bin=codex_bin,
                timeout=timeout,
                strict_semantics=strict_semantics,
                correction_attempts=correction_attempts,
            ): job
            for job in selected
        }
        for future in as_completed(futures):
            results.append(future.result())
    difficulty_count = 0
    coverage_count = 0
    both_count = 0
    aggregate_movement = 0.0
    feature_cells: set[tuple[str, str, str]] = set()
    capability_cells: set[tuple[str, int]] = set()
    for result in results:
        if result.get("output_status") != "benchmark":
            continue
        card_path = output_root / result["evol_id"] / "task_card.json"
        if not card_path.is_file():
            continue
        card = read_object(card_path)
        gate = card.get("benchmark_gate") or {}
        difficulty = gate.get("difficulty_growth") is True
        breadth = gate.get("coverage_growth") is True
        difficulty_count += difficulty
        coverage_count += breadth
        both_count += difficulty and breadth
        aggregate_movement += float(gate.get("difficulty_net_movement") or 0)
        software = str(card.get("software") or "")
        for row in card.get("coverage_delta") or []:
            if isinstance(row, dict):
                feature_cells.add((software, str(row.get("category") or ""), str(row.get("operation") or "")))
        for row in card.get("capability_coverage_delta") or []:
            if isinstance(row, dict) and isinstance(row.get("intensity"), int):
                capability_cells.add((str(row.get("dimension") or ""), row["intensity"]))
    round_objectives = {
        "schema_version": "benchmark_round_objectives.v1",
        "policy_version": POLICY_VERSION,
        "selected_task_count": sum(result.get("output_status") == "benchmark" for result in results),
        "difficulty_growth_task_count": difficulty_count,
        "coverage_growth_task_count": coverage_count,
        "both_growth_task_count": both_count,
        "aggregate_difficulty_movement": aggregate_movement,
        "new_taxonomy_operations": [list(row) for row in sorted(feature_cells)],
        "new_capability_intensity_cells": [list(row) for row in sorted(capability_cells)],
        "difficulty_frontier_growth": difficulty_count > 0 and aggregate_movement > 0,
        "coverage_growth": coverage_count > 0 and bool(feature_cells or capability_cells),
    }
    round_objectives["round_objectives_met"] = (
        round_objectives["difficulty_frontier_growth"] and round_objectives["coverage_growth"]
    )
    summary = {
        "schema_version": "benchmark_evolver_run_summary.v1",
        "evidence_policy_version": POLICY_VERSION,
        "campaign_id": manifest["campaign_id"],
        "target_round": manifest["target_round"],
        "auth_status": auth,
        "total": len(results),
        "success": sum(row["success"] for row in results),
        "failed": sum(not row["success"] for row in results),
        "round_objectives": round_objectives,
        "results": results,
    }
    write_json(run_dir / "run_summary.json", summary)
    return summary
