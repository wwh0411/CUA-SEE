"""Trajectory discovery, evidence normalization, and cohort joining."""

from __future__ import annotations

import json
import re
import statistics
from pathlib import Path
from typing import Any, Iterable

from .io_utils import source_round


OUTCOMES = ("pass", "partial", "fail", "censored", "confounded", "invalid")


def extract_steps(value: Any) -> list[dict[str, Any]]:
    if isinstance(value, list):
        return [row for row in value if isinstance(row, dict)]
    if not isinstance(value, dict):
        return []
    if isinstance(value.get("traj"), list):
        return [row for row in value["traj"] if isinstance(row, dict)]
    zero = value.get("0")
    if isinstance(zero, dict) and isinstance(zero.get("traj"), list):
        return [row for row in zero["traj"] if isinstance(row, dict)]
    for row in value.values():
        if isinstance(row, dict) and isinstance(row.get("traj"), list):
            return [item for item in row["traj"] if isinstance(item, dict)]
    return []


def _checkpoint_summary(path: Path) -> tuple[list[dict[str, Any]], list[str]]:
    if not path.is_file():
        return [], ["missing_checkpoints"]
    rows: list[dict[str, Any]] = []
    flags: list[str] = []
    for number, line in enumerate(path.read_text().splitlines(), 1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            flags.append(f"checkpoint_json_error:{number}")
            continue
        if not isinstance(row, dict):
            flags.append(f"checkpoint_not_object:{number}")
            continue
        rows.append(row)
        if (
            row.get("ok") is False
            or row.get("exec_error")
            or row.get("vm_error")
            or row.get("error")
            or row.get("exception")
        ):
            flags.append(f"checkpoint_runtime_error:{number}")
    if not rows:
        flags.append("empty_checkpoints")
    return rows, flags


def _termination(steps: list[dict[str, Any]], max_steps: int) -> str:
    if max_steps and len(steps) >= max_steps:
        return "step_limit"
    if not steps:
        return "unknown"
    action = steps[-1].get("action")
    if isinstance(action, dict):
        value = str(action.get("action_type") or "unknown").casefold()
        return "finished" if value in {"done", "finish", "finished", "stop"} else value
    return "unknown"


def normalize_run(
    task_id: str,
    run_dir: str | Path,
    *,
    agent_id: str,
    model_id: str = "unknown",
    environment_id: str = "unknown",
    evaluator_version: str = "unknown",
    max_steps: int = 50,
    pass_threshold: float = 0.99,
    fail_threshold: float = 0.01,
) -> dict[str, Any] | None:
    root = Path(run_dir)
    result_path = root / "result.txt"
    traj_path = root / "traj.json"
    checkpoint_path = root / "checkpoints.jsonl"
    setup_preflight_path = root / "setup_preflight.json"
    if not any(path.is_file() for path in (result_path, traj_path, checkpoint_path)):
        return None

    flags: list[str] = []
    score: float | None = None
    steps: list[dict[str, Any]] = []
    if result_path.is_file():
        try:
            score = float(result_path.read_text().splitlines()[0].strip())
        except (ValueError, IndexError):
            flags.append("invalid_result")
    else:
        flags.append("missing_result")
    if traj_path.is_file():
        try:
            steps = extract_steps(json.loads(traj_path.read_text()))
        except json.JSONDecodeError:
            flags.append("invalid_trajectory")
    else:
        flags.append("missing_trajectory")
    if not steps:
        flags.append("empty_trajectory")
    checkpoints, checkpoint_flags = _checkpoint_summary(checkpoint_path)
    flags.extend(checkpoint_flags)
    setup_status = "unknown"
    if setup_preflight_path.is_file():
        try:
            setup_preflight = json.loads(setup_preflight_path.read_text())
        except json.JSONDecodeError:
            flags.append("invalid_setup_preflight")
            setup_status = "invalid"
        else:
            if not isinstance(setup_preflight, dict) or setup_preflight.get("ok") is not True:
                flags.append("setup_preflight_failed")
                setup_status = "invalid"
            else:
                setup_status = "valid"
    flags = list(dict.fromkeys(flags))

    # Legacy runs without checkpoints remain usable with an explicit warning.
    blocking = [flag for flag in flags if flag != "missing_checkpoints"]
    clean = not blocking
    quality = "clean" if clean else (
        "confounded"
        if any(flag.startswith("checkpoint_runtime_error") for flag in flags)
        else "invalid"
    )
    termination = _termination(steps, max_steps)
    if not clean:
        outcome = "confounded" if quality == "confounded" else "invalid"
    elif termination == "step_limit":
        outcome = "censored"
    elif score is None:
        outcome = "invalid"
    elif score >= pass_threshold:
        outcome = "pass"
    elif score <= fail_threshold:
        outcome = "fail"
    else:
        outcome = "partial"

    goal = ""
    if steps:
        goal = str(steps[0].get("task_goal") or steps[0].get("goal") or "")
    checkpoint_valid = None if "missing_checkpoints" in flags else not checkpoint_flags
    return {
        "schema_version": "cohort_observation.v1",
        "task_id": task_id,
        "base_task_family": re.sub(r"-e\d+$", "", task_id),
        "agent_id": agent_id,
        "model_id": model_id,
        "run_id": root.name,
        "trajectory_path": str(root.resolve()),
        "environment_id": environment_id,
        "evaluator_version": evaluator_version,
        "score": score,
        "execution_valid": clean,
        "clean": clean,
        "quality_status": quality,
        "quality_flags": flags,
        "checkpoint_runtime_valid": checkpoint_valid,
        "passed_count": sum(bool(row.get("passed") or row.get("ok")) for row in checkpoints),
        "total": len(checkpoints),
        "outcome_class": outcome,
        "n_steps": len(steps),
        "max_steps": max_steps,
        "termination": termination,
        "checkpoint_results": checkpoints,
        "task_goal": goal,
        "validity": {
            "setup": setup_status,
            "evaluator": "valid" if checkpoint_valid is not False else "invalid",
            "comparison": "compatible" if clean else "confounded",
        },
        "evidence_available": {
            "trajectory": traj_path.is_file(),
            "checkpoints": checkpoint_path.is_file(),
            "snapshots": any(root.glob("snapshot_step_*.json")),
            "screenshots": any((root / "screenshots").glob("*.png")),
        },
    }


def _agent_round_root(shared: Path, agent: str, round_name: str, layout: str) -> Path:
    if layout == "agent-first":
        return shared / agent / round_name
    if layout == "round-first":
        return shared / round_name / agent
    first = shared / agent / round_name
    second = shared / round_name / agent
    existing = [path for path in (first, second) if path.is_dir()]
    if len(existing) > 1:
        raise ValueError(f"ambiguous trajectory layout for {agent}: {existing}")
    return existing[0] if existing else first


def scan_shared_root(
    traj_dir: str | Path,
    *,
    target_round: str,
    agents: Iterable[str] = ("kimi", "seed", "gemini"),
    layout: str = "auto",
    max_steps: int = 50,
    pass_threshold: float = 0.99,
    fail_threshold: float = 0.01,
) -> dict[str, list[dict[str, Any]]]:
    root = Path(traj_dir).expanduser().resolve()
    if not root.is_dir():
        raise FileNotFoundError(root)
    round_name = source_round(target_round)
    result: dict[str, list[dict[str, Any]]] = {}
    for agent in agents:
        agent_root = _agent_round_root(root, agent, round_name, layout)
        observations: list[dict[str, Any]] = []
        if agent_root.is_dir():
            for task_dir in sorted(path for path in agent_root.iterdir() if path.is_dir()):
                direct = normalize_run(
                    task_dir.name,
                    task_dir,
                    agent_id=agent,
                    max_steps=max_steps,
                    pass_threshold=pass_threshold,
                    fail_threshold=fail_threshold,
                )
                if direct:
                    observations.append(direct)
                for run_dir in sorted(path for path in task_dir.iterdir() if path.is_dir()):
                    row = normalize_run(
                        task_dir.name,
                        run_dir,
                        agent_id=agent,
                        max_steps=max_steps,
                        pass_threshold=pass_threshold,
                        fail_threshold=fail_threshold,
                    )
                    if row:
                        observations.append(row)
        result[agent] = observations
    return result


def join_cohort(
    observations: dict[str, list[dict[str, Any]]],
    *,
    minimum_observed_agents: int = 1,
    minimum_clean_agents: int = 1,
    task_ids: set[str] | None = None,
) -> list[dict[str, Any]]:
    by_agent: dict[str, dict[str, list[dict[str, Any]]]] = {}
    all_ids: set[str] = set()
    for agent, rows in observations.items():
        grouped: dict[str, list[dict[str, Any]]] = {}
        for row in rows:
            grouped.setdefault(row["task_id"], []).append(row)
            all_ids.add(row["task_id"])
        by_agent[agent] = grouped
    if task_ids is not None:
        all_ids &= task_ids

    expected = list(observations)
    joined: list[dict[str, Any]] = []
    for task_id in sorted(all_ids):
        agent_runs = {
            agent: by_agent[agent][task_id]
            for agent in expected
            if task_id in by_agent[agent]
        }
        if len(agent_runs) < minimum_observed_agents:
            continue
        clean_agents = sorted(
            agent for agent, rows in agent_runs.items() if any(row["clean"] for row in rows)
        )
        if len(clean_agents) < minimum_clean_agents:
            continue
        all_runs = [row for rows in agent_runs.values() for row in rows]
        clean_runs = [row for row in all_runs if row["clean"]]
        per_agent_medians = {
            agent: statistics.median(
                row["score"] for row in rows if row["clean"] and row["score"] is not None
            )
            for agent, rows in agent_runs.items()
            if any(row["clean"] and row["score"] is not None for row in rows)
        }
        goals = {" ".join(row["task_goal"].split()).casefold() for row in all_runs if row["task_goal"]}
        joined.append(
            {
                "source_task_id": task_id,
                "expected_agents": expected,
                "observed_agents": sorted(agent_runs),
                "missing_agents": [agent for agent in expected if agent not in agent_runs],
                "clean_agents": clean_agents,
                "unclean_agents": sorted(set(agent_runs) - set(clean_agents)),
                "agent_runs": agent_runs,
                "episode_count": len(all_runs),
                "clean_episode_count": len(clean_runs),
                "outcome_counts": {
                    outcome: sum(row["outcome_class"] == outcome for row in all_runs)
                    for outcome in OUTCOMES
                },
                "per_agent_median_score": per_agent_medians,
                "cohort_median_score": statistics.median(per_agent_medians.values()),
                "median_steps": statistics.median(row["n_steps"] for row in clean_runs),
                "instruction_consistent": len(goals) <= 1,
                "instruction_variants": sorted(goals),
            }
        )
    joined.sort(
        key=lambda row: (
            -len(row["clean_agents"]),
            -len(row["observed_agents"]),
            -row["cohort_median_score"],
            row["median_steps"],
            row["source_task_id"],
        )
    )
    return joined
