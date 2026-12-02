#!/usr/bin/env python3
"""
run_task_evolver_parallel_codex.py - Run diagnostic task evolution with Codex.

The default workflow runs diagnostic-batch-planner once to write
evolve_diagnose/<round>/dispatch.jsonl, then runs
diagnostic-task-evolver in parallel for each dispatch row.

The diagnostic skills and dispatch schema are CLI-agnostic; this file only
provides the Codex CLI runner for that shared workflow.

This runner is intended to be executed on Linux against local absolute
trajectory paths. The execution backend is explicit and isolated:

* ``openai-api`` uses only the OpenAI-compatible API key and direct provider settings.
* ``codex-subscription`` uses only Codex CLI's saved ChatGPT subscription auth.

Neither backend falls back to the other or inherits a model provider from the
user's Codex config.

Usage:
    python3 scripts/run_task_evolver_parallel_codex.py \\
        --traj-dir /path/to/trajectories/round2 \\
        --round e3 --concurrency 3 --min-score 0.0 --max-steps 50 \\
        --backend openai-api --model gpt-5.5 --n 5

    python3 scripts/run_task_evolver_parallel_codex.py \\
        --traj-dir /path/to/trajectories/round2 \\
        --round e3 --backend codex-subscription \\
        --codex-home /srv/codex-home --model gpt-5.5 --n 5

    python3 scripts/run_task_evolver_parallel_codex.py \\
        --traj-dir /path/to/trajectories/round2 \\
        --round e3 --reuse-dispatch

traj-dir format:
    /local/path/...              — local directory
    server:/remote/path/...     — user-configured SSH host

Token / cost accounting:
    Codex emits token usage in every `turn.completed` event
    (input_tokens / cached_input_tokens / output_tokens / reasoning_output_tokens).
    These are summed across turns and recorded in stats.json + the run summary.
    Codex does NOT emit a dollar cost, so cost_usd stays None unless a future
    build adds `total_cost_usd` to the usage event (we capture it if present).
"""

import argparse
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from diagnostic_output_validation import (  # noqa: E402
    evolved_output_valid,
    rejected_output_valid,
    validate_output_dir,
)
from osworld_task_identity import canonical_task_software, normalize_software  # noqa: E402

os.environ.setdefault("DISABLE_AUTOUPDATER", "1")

# Stagger process starts to avoid simultaneous upstream rate-limiting on the
# model gateway. Each spawned process waits (counter * stagger) seconds.
_start_lock = threading.Lock()
_start_counter = 0
_START_STAGGER_SECS = 2

BACKEND_OPENAI_API = "openai-api"
BACKEND_CODEX_SUBSCRIPTION = "codex-subscription"
BACKEND_CHOICES = (BACKEND_OPENAI_API, BACKEND_CODEX_SUBSCRIPTION)
DEFAULT_API_KEY_FILE = "~/.config/cua-see/api_key"

# Provider/auth variables are allowlisted per backend. In particular,
# CODEX_API_KEY is supported by ``codex exec`` and must never leak into a
# subscription run.
_PROVIDER_ENV_VARS = {
    "ANTHROPIC_API_KEY",
    "ANTHROPIC_AUTH_TOKEN",
    "ANTHROPIC_BASE_URL",
    "CODEX_ACCESS_TOKEN",
    "CODEX_API_KEY",
    "CODEX_BASE_URL",
    "MR_KEY",
    "OPENAI_API_KEY",
    "OPENAI_BASE_URL",
    "OPENAI_API_KEY",
}

# ─── Argument Parsing ────────────────────────────────────────────────────────


def parse_args():
    p = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    p.add_argument("--traj-dir", required=True, help="Path to trajectory directory (prefer local absolute path)")
    p.add_argument("--round", default="e4", help="Evolution round: e1, e2, e3, ... (default: e4)")
    p.add_argument("--concurrency", type=int, default=3, help="Max parallel codex instances (default: 3)")
    p.add_argument("--min-score", type=float, default=0.0, help="Minimum score threshold (default: 0.0)")
    p.add_argument("--max-steps", type=int, default=50, help="Maximum step count filter (default: 50)")
    p.add_argument(
        "--n",
        type=int,
        default=None,
        help="Max pending dispatch jobs to run in this invocation; planning still covers all candidates (default: all pending)",
    )
    p.add_argument(
        "--model",
        default="gpt-5.5",
        help="Model slug passed explicitly to the selected backend (default: gpt-5.5)",
    )
    p.add_argument("--agent-id", default=None, help="Evaluated agent/campaign id (default: trajectory directory basename)")
    p.add_argument("--eval-model-id", default=None, help="Model id that produced the input trajectories, when known")
    p.add_argument("--pass-threshold", type=float, default=0.99, help="Score treated as pass evidence for planner (default: 0.99)")
    p.add_argument("--fail-threshold", type=float, default=0.01, help="Score treated as fail evidence for planner (default: 0.01)")
    p.add_argument(
        "--codex-bin",
        default=None,
        help="Path to the codex executable (default: auto-detect via PATH, fall back to 'codex')",
    )
    p.add_argument(
        "--backend",
        choices=BACKEND_CHOICES,
        default=BACKEND_CODEX_SUBSCRIPTION,
        help=(
            "Execution/auth backend: openai-api uses its API key; "
            "codex-subscription uses saved ChatGPT auth (default: codex-subscription)"
        ),
    )
    p.add_argument(
        "--codex-home",
        default=None,
        help=(
            "CODEX_HOME containing ChatGPT subscription auth; valid only with "
            "--backend codex-subscription"
        ),
    )
    p.add_argument(
        "--timeout",
        type=int,
        default=2700,
        help="Per-task wall-clock kill timeout in seconds; 0 disables (default: 2700 = 45min)",
    )
    p.add_argument(
        "--max-turns",
        type=int,
        default=None,
        help="(Codex has no native turn cap) kept for interface parity; not enforced. Use --timeout as the real limiter.",
    )
    p.add_argument(
        "--coverage-report",
        default=None,
        help="Legacy coverage report hint; passed through to planner prompt if supplied",
    )
    p.add_argument(
        "--output-dir",
        "--task-evolution-dir",
        dest="task_evolution_dir",
        default="evolve_diagnose",
        help="Root for all diagnostic evolution outputs; old --task-evolution-dir name remains an alias (default: evolve_diagnose)",
    )
    p.add_argument(
        "--dispatch-file",
        default=None,
        help="Existing or desired dispatch.jsonl path (default: evolve_diagnose/<round>/dispatch.jsonl)",
    )
    p.add_argument(
        "--reuse-dispatch",
        action="store_true",
        help="Skip batch planner and reuse --dispatch-file or the default evolve_diagnose dispatch.jsonl",
    )
    p.add_argument(
        "--planner-only",
        action="store_true",
        help="Run only diagnostic-batch-planner and stop after dispatch.jsonl is generated",
    )
    p.add_argument(
        "--planner-timeout",
        type=int,
        default=3600,
        help="Batch planner wall-clock kill timeout in seconds; 0 disables (default: 3600)",
    )
    p.add_argument(
        "--previous-round",
        dest="previous_rounds",
        action="append",
        default=[],
        help="Previous diagnostic/evolution round directory to mention to the planner; repeatable",
    )
    p.add_argument(
        "--software-scope",
        default=None,
        help="Optional software filter for diagnostic-batch-planner",
    )
    p.add_argument(
        "--feature-taxonomy-dir",
        default=".agents/skills/task-evolver/taxonomies",
        help="Feature taxonomy directory for diagnostic planning/evolution",
    )
    p.add_argument(
        "--rerun-existing",
        action="store_true",
        help="Do not skip dispatch rows whose evolved_task.json or rejected_task.json already exists",
    )
    p.add_argument(
        "--stagger",
        type=float,
        default=float(_START_STAGGER_SECS),
        help="Seconds to stagger each successive process start (default: 2.0; 0 disables)",
    )
    p.add_argument(
        "--proxy",
        default=None,
        help="HTTP(S) proxy to set for child processes, e.g. http://localhost:7890. "
        "Default: do not override the parent process proxy settings.",
    )
    p.add_argument(
        "--reasoning-effort",
        default=None,
        choices=["low", "medium", "high", "xhigh"],
        help="Pass an explicit model reasoning effort (default: Codex/model default).",
    )
    p.add_argument("--no-ephemeral", action="store_true", help="Persist codex session files to disk (default: ephemeral)")
    p.add_argument("--no-bypass", action="store_true", help="Do NOT bypass approvals/sandbox (default: full bypass for automation)")
    p.add_argument(
        "--api-key",
        default=None,
        help=(
            "OpenAI-compatible API key; valid only with --backend openai-api "
            "(default: OPENAI_API_KEY)"
        ),
    )
    p.add_argument(
        "--api-key-file",
        default=None,
        help=(
            "Fallback OpenAI-compatible API key file; valid only with --backend openai-api "
            f"(default: {DEFAULT_API_KEY_FILE})"
        ),
    )
    p.add_argument("--dry-run", action="store_true", help="Print tasks that would be evolved, but don't run codex")
    args = p.parse_args()
    if not re.fullmatch(r"e[1-9]\d*", args.round):
        p.error("--round must use the eN form, for example e5")
    if args.n is not None and args.n < 1:
        p.error("--n must be at least 1")
    if not 0 <= args.fail_threshold <= args.pass_threshold <= 1:
        p.error("thresholds must satisfy 0 <= fail <= pass <= 1")
    validate_backend_args(args, parser=p)
    return args


# ─── Remote / Local Path Helpers ─────────────────────────────────────────────


def parse_traj_dir(traj_dir: str):
    """Return (server, remote_path) where server is None for local paths."""
    m = re.match(r"^(\w+):(.+)$", traj_dir)
    if m:
        return m.group(1), m.group(2)
    return None, traj_dir


def run_remote(server: str, cmd: str) -> str:
    result = subprocess.run(["ssh", server, cmd], capture_output=True, text=True, timeout=60)
    return result.stdout


def run_local(cmd: str) -> str:
    result = subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=60)
    return result.stdout


# ─── Phase 1: Scan Trajectory Directory ──────────────────────────────────────
# (Identical to the claude runner — the scan logic is CLI-agnostic.)


def _trajectory_record_from_run(task_id: str, run_dir: str) -> dict | None:
    """Read one rollout run using per-step verifier semantics.

    ``result.txt`` is the terminal-state score and may regress to zero after a
    task was already satisfied (for example when an instruction asks the agent
    to quit an application).  Diagnostic evolution therefore uses the maximum
    across the terminal result and all successful per-step probes.  This also
    covers a task completed by the final action after the last per-step
    snapshot.  An all-failed probe stream is exposed explicitly so a planner
    cannot mistake it for a clean capability failure.
    """
    result_file = os.path.join(run_dir, "result.txt")
    traj_file = os.path.join(run_dir, "traj.json")
    if not (os.path.exists(result_file) and os.path.exists(traj_file)):
        return None

    try:
        terminal_score = float(Path(result_file).read_text().splitlines()[0].strip())
        traj_data = json.loads(Path(traj_file).read_text())
        traj_steps = traj_data.get("0", {}).get("traj", [])
        task_goal = traj_steps[0]["task_goal"] if traj_steps else "N/A"
    except (OSError, ValueError, KeyError, json.JSONDecodeError):
        return None

    checkpoint_file = os.path.join(run_dir, "checkpoints.jsonl")
    probe_ok_count = 0
    probe_error_count = 0
    checkpoint_scores: list[tuple[float, int | None]] = []
    checkpoint_present = os.path.isfile(checkpoint_file)
    if checkpoint_present:
        try:
            for raw_line in Path(checkpoint_file).read_text().splitlines():
                if not raw_line.strip():
                    continue
                row = json.loads(raw_line)
                if row.get("ok") is True:
                    probe_ok_count += 1
                    value = row.get("score")
                    if isinstance(value, (int, float)):
                        checkpoint_scores.append((float(value), row.get("step_num")))
                else:
                    probe_error_count += 1
        except (OSError, json.JSONDecodeError):
            checkpoint_scores = []
            probe_ok_count = 0
            probe_error_count = 0

    if checkpoint_scores:
        checkpoint_score, checkpoint_best_step = max(checkpoint_scores, key=lambda item: item[0])
        score = max(terminal_score, checkpoint_score)
        if checkpoint_score > terminal_score:
            score_source = "checkpoint_max"
            best_step = checkpoint_best_step
        elif terminal_score > checkpoint_score:
            score_source = "terminal_max"
            best_step = None
        else:
            score_source = "checkpoint_and_terminal"
            best_step = checkpoint_best_step
        probe_health = "healthy"
    else:
        score = terminal_score
        best_step = None
        score_source = "terminal_result"
        if checkpoint_present and probe_ok_count == 0:
            probe_health = "all_failed" if probe_error_count else "empty"
        elif checkpoint_present:
            probe_health = "ok_without_score"
        else:
            probe_health = "missing"

    return {
        "task_id": task_id,
        "task_path": run_dir,
        "score": score,
        "terminal_score": terminal_score,
        "score_source": score_source,
        "best_step": best_step,
        "probe_health": probe_health,
        "probe_ok_count": probe_ok_count,
        "probe_error_count": probe_error_count,
        "n_steps": len(traj_steps),
        "task_goal": task_goal[:80],
        "run_mtime": max(os.path.getmtime(result_file), os.path.getmtime(traj_file)),
    }


def _trajectory_record_rank(record: dict) -> tuple[int, float]:
    """Prefer interpretable evidence and then the newest replicate.

    Do not select the highest-scoring replicate: that would turn retries into
    optimistic cherry-picking.  A healthy per-step run beats an all-failed
    probe stream; among equally healthy runs the latest retry is authoritative.
    """
    health_rank = {
        "healthy": 4,
        "ok_without_score": 3,
        "missing": 2,
        "empty": 1,
        "all_failed": 0,
    }
    return health_rank.get(record.get("probe_health"), 0), float(record.get("run_mtime", 0.0))

SCAN_SCRIPT = r"""
import os, json, glob, sys

def record_from_run(task_id, run_dir):
    result_file = os.path.join(run_dir, "result.txt")
    traj_file = os.path.join(run_dir, "traj.json")
    if not (os.path.exists(result_file) and os.path.exists(traj_file)):
        return None
    try:
        terminal_score = float(open(result_file).read().splitlines()[0].strip())
        traj_data = json.load(open(traj_file))
        traj_steps = traj_data.get("0", {}).get("traj", [])
        task_goal = traj_steps[0]["task_goal"] if traj_steps else "N/A"
    except Exception:
        return None

    checkpoint_file = os.path.join(run_dir, "checkpoints.jsonl")
    checkpoint_present = os.path.isfile(checkpoint_file)
    probe_ok_count = 0
    probe_error_count = 0
    checkpoint_scores = []
    if checkpoint_present:
        try:
            for raw_line in open(checkpoint_file):
                if not raw_line.strip():
                    continue
                row = json.loads(raw_line)
                if row.get("ok") is True:
                    probe_ok_count += 1
                    value = row.get("score")
                    if isinstance(value, (int, float)):
                        checkpoint_scores.append((float(value), row.get("step_num")))
                else:
                    probe_error_count += 1
        except Exception:
            checkpoint_scores = []
            probe_ok_count = 0
            probe_error_count = 0

    if checkpoint_scores:
        checkpoint_score, checkpoint_best_step = max(checkpoint_scores, key=lambda item: item[0])
        score = max(terminal_score, checkpoint_score)
        if checkpoint_score > terminal_score:
            score_source = "checkpoint_max"
            best_step = checkpoint_best_step
        elif terminal_score > checkpoint_score:
            score_source = "terminal_max"
            best_step = None
        else:
            score_source = "checkpoint_and_terminal"
            best_step = checkpoint_best_step
        probe_health = "healthy"
    else:
        score = terminal_score
        best_step = None
        score_source = "terminal_result"
        if checkpoint_present and probe_ok_count == 0:
            probe_health = "all_failed" if probe_error_count else "empty"
        elif checkpoint_present:
            probe_health = "ok_without_score"
        else:
            probe_health = "missing"

    return {
        "task_id": task_id,
        "task_path": run_dir,
        "score": score,
        "terminal_score": terminal_score,
        "score_source": score_source,
        "best_step": best_step,
        "probe_health": probe_health,
        "probe_ok_count": probe_ok_count,
        "probe_error_count": probe_error_count,
        "n_steps": len(traj_steps),
        "task_goal": task_goal[:80],
        "run_mtime": max(os.path.getmtime(result_file), os.path.getmtime(traj_file)),
    }

def record_rank(record):
    health_rank = {"healthy": 4, "ok_without_score": 3, "missing": 2, "empty": 1, "all_failed": 0}
    return health_rank.get(record.get("probe_health"), 0), float(record.get("run_mtime", 0.0))

traj_dir = sys.argv[1]
records = []

for task_id in os.listdir(traj_dir):
    task_path = os.path.join(traj_dir, task_id)
    if not os.path.isdir(task_path):
        continue

    candidates = []
    direct = record_from_run(task_id, task_path)
    if direct is not None:
        candidates.append(direct)
    for run_dir in sorted(glob.glob(os.path.join(task_path, "*"))):
        if os.path.isdir(run_dir):
            record = record_from_run(task_id, run_dir)
            if record is not None:
                candidates.append(record)
    if candidates:
        records.append(max(candidates, key=record_rank))

best = {}
for r in records:
    tid = r["task_id"]
    if tid not in best or record_rank(r) > record_rank(best[tid]):
        best[tid] = r

for r in best.values():
    r.pop("run_mtime", None)
    print(json.dumps(r))
"""


def scan_local(traj_dir_path: str) -> list:
    """In-process scan of a LOCAL trajectory directory.

    Returns normalized trajectory evidence, preferring a healthy per-step run
    and then the newest replicate per task id. No temp files / subprocesses.
    """
    records = []
    try:
        entries = os.listdir(traj_dir_path)
    except FileNotFoundError:
        return records

    for task_id in entries:
        task_path = os.path.join(traj_dir_path, task_id)
        if not os.path.isdir(task_path):
            continue

        candidates = []
        direct = _trajectory_record_from_run(task_id, task_path)
        if direct is not None:
            candidates.append(direct)
        for run_dir in sorted(glob.glob(os.path.join(task_path, "*"))):
            if not os.path.isdir(run_dir):
                continue
            record = _trajectory_record_from_run(task_id, run_dir)
            if record is not None:
                candidates.append(record)
        if candidates:
            records.append(max(candidates, key=_trajectory_record_rank))

    best = {}
    for r in records:
        tid = r["task_id"]
        if tid not in best or _trajectory_record_rank(r) > _trajectory_record_rank(best[tid]):
            best[tid] = r
    normalized = []
    for record in best.values():
        record = dict(record)
        record.pop("run_mtime", None)
        normalized.append(record)
    return normalized


def scan_traj_dir(server, remote_path):
    """Return list of {task_id, task_path, score, n_steps, task_goal} dicts.

    Local paths are scanned in-process (no temp files). Remote server paths use
    an ssh + scan-script approach (the script is written to the REMOTE /tmp).
    """
    if not server:
        return scan_local(remote_path)

    script_path = "/tmp/_evolver_scan_codex.py"
    script_content = SCAN_SCRIPT.strip()
    subprocess.run(
        ["ssh", server, f"cat > {script_path}"],
        input=script_content, text=True, check=True, timeout=10,
    )
    out = run_remote(server, f"python3 {script_path} {remote_path}")

    records = []
    for line in out.strip().splitlines():
        line = line.strip()
        if line:
            try:
                records.append(json.loads(line))
            except json.JSONDecodeError:
                pass
    return records


# ─── Skip Logic ──────────────────────────────────────────────────────────────


def round_num_from_id(round_param: str) -> int:
    m = re.search(r"(\d+)$", str(round_param))
    if not m:
        raise ValueError(f"round must end with a number, got {round_param!r}")
    return int(m.group(1))


_SCOPED_UUID_ROUND_RE = re.compile(
    r"^(?:(?P<scope>.+)-)?"
    r"(?P<uuid>[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
    r"[0-9a-fA-F]{4}-[0-9a-fA-F]{12})"
    r"(?P<round>-[er][0-9]+)$"
)


def normalize_inherited_task_scope(source_task_id: str) -> str:
    """Collapse an accidentally repeated agent scope before the next round.

    Published trajectories are agent-scoped.  A legacy publisher could turn
    ``kimi-<uuid>-e2`` into ``kimi-kimi-<uuid>-e2``.  Keep one scope so the
    repetition cannot grow in later evolution rounds.  Non-UUID task IDs and
    compound, non-repeated scopes are preserved unchanged.
    """
    match = _SCOPED_UUID_ROUND_RE.fullmatch(source_task_id)
    if not match or not match.group("scope"):
        return source_task_id
    scope_parts = match.group("scope").split("-")
    if len(set(scope_parts)) != 1:
        return source_task_id
    return f"{scope_parts[0]}-{match.group('uuid')}{match.group('round')}"


def derive_evol_id(source_task_id: str, round_param) -> str:
    source_task_id = normalize_inherited_task_scope(source_task_id)
    base = re.sub(r"-[er]\d+$", "", source_task_id)
    if isinstance(round_param, int):
        suffix = f"e{round_param}"
    else:
        suffix = str(round_param)
    return f"{base}-{suffix}"


def collect_already_evolved(candidates: list, round_param, task_evolution_dir: str = "evolve_diagnose") -> set:
    """Return set of task_ids whose output file already exists."""
    already = set()
    evol_base = Path(task_evolution_dir)
    if not evol_base.exists():
        return already
    for r in candidates:
        evol_id = derive_evol_id(r["task_id"], round_param)
        out_dir = evol_base / evol_id
        if (out_dir / "evolved_task.json").exists() or (out_dir / "rejected_task.json").exists():
            already.add(r["task_id"])
    return already


def default_dispatch_path(args) -> Path:
    if args.dispatch_file:
        return Path(args.dispatch_file)
    return Path(args.task_evolution_dir) / args.round / "dispatch.jsonl"


def dispatch_source_task_id(row: dict) -> str:
    return (
        row.get("source_task_id")
        or row.get("task_id")
        or row.get("id")
        or row.get("job_id")
        or "unknown-task"
    )


def dispatch_job_id(row: dict, idx: int) -> str:
    raw = row.get("job_id") or f"job-{idx:04d}"
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", str(raw))


def output_dir_for_dispatch(row: dict, args) -> Path:
    if row.get("output_dir"):
        return Path(row["output_dir"])
    return Path(args.task_evolution_dir) / derive_evol_id(dispatch_source_task_id(row), args.round)


def dispatch_completed(row: dict, args) -> bool:
    out_dir = output_dir_for_dispatch(row, args)
    return evolved_output_valid(out_dir) or rejected_output_valid(out_dir)


def _candidate_source_ids(task_id: str) -> list[str]:
    ids = [task_id]
    stripped = re.sub(r"-[er]\d+$", "", task_id)
    if stripped not in ids:
        ids.append(stripped)
    return ids


def find_source_task_metadata(task_id: str) -> dict:
    """Best-effort lookup of the original OSWorld task JSON."""
    for candidate_id in _candidate_source_ids(task_id):
        for path in PROJECT_ROOT.glob(f"evaluation_examples/examples/*/{candidate_id}.json"):
            try:
                data = json.loads(path.read_text())
            except Exception:
                data = {}
            related_apps = data.get("related_apps") or (
                [] if not data.get("snapshot") else [data.get("snapshot")]
            )
            return {
                "source_task_path": str(path),
                "software": canonical_task_software(data, path),
                "related_apps": related_apps,
            }
    return {}


def enrich_trajectory_record(record: dict) -> dict:
    enriched = dict(record)
    meta = find_source_task_metadata(enriched.get("task_id", ""))
    for key, value in meta.items():
        if value not in (None, "", []):
            enriched[key] = value
    return enriched


def build_candidate_manifest(records: list, candidates: list, args) -> dict:
    _, traj_path = parse_traj_dir(args.traj_dir)
    return {
        "schema_version": "candidate_manifest.v1",
        "round": args.round,
        "traj_dir": args.traj_dir,
        "agent_id": args.agent_id or Path(traj_path.rstrip("/")).name,
        "eval_model_id": args.eval_model_id,
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "filters": {
            "min_score": args.min_score,
            "max_steps": args.max_steps,
            "pass_threshold": args.pass_threshold,
            "fail_threshold": args.fail_threshold,
            "run_limit": args.n,
            "dispatch_scope": "all_candidates",
            "software_scope": args.software_scope,
        },
        "all_trajectories": [enrich_trajectory_record(r) for r in records],
        "candidates": [enrich_trajectory_record(r) for r in candidates],
    }


def manifest_candidate_map(manifest: dict) -> dict:
    return {
        r["task_id"]: r
        for r in manifest.get("candidates", [])
        if r.get("task_id")
    }


# ─── Progress Tracking ───────────────────────────────────────────────────────


class Progress:
    def __init__(self, total: int, concurrency: int):
        self.total = total
        self.concurrency = concurrency
        self.done = 0
        self.failed = 0
        self.running = set()
        self.lock = threading.Lock()
        self.start_time = time.time()

    def start_task(self, task_id: str):
        with self.lock:
            self.running.add(task_id[:30])
            self._print()

    def finish_task(self, task_id: str, success: bool):
        with self.lock:
            self.running.discard(task_id[:30])
            self.done += 1
            if not success:
                self.failed += 1
            self._print()

    def _print(self):
        elapsed = int(time.time() - self.start_time)
        rate = self.done / elapsed if elapsed > 0 else 0
        eta = int((self.total - self.done) / rate) if rate > 0 else 0
        running_str = ", ".join(sorted(self.running)) or "—"
        print(
            f"\r[{self.done}/{self.total}] ok={self.done - self.failed} fail={self.failed}"
            f" | elapsed={elapsed}s eta={eta}s"
            f" | running: {running_str[:80]}",
            end="", flush=True,
        )

    def finish_all(self):
        print()  # newline after progress line


# ─── Codex JSONL event parsing ───────────────────────────────────────────────
#
# `codex exec --json` emits JSONL events with this top-level schema:
#   {"type":"thread.started","thread_id":...}
#   {"type":"turn.started"}
#   {"type":"item.started","item":{...}}            (optional; announces an item)
#   {"type":"item.completed","item":{"id","type",...}}   (the real content)
#   {"type":"turn.completed","usage":{input_tokens,cached_input_tokens,
#                                     output_tokens,reasoning_output_tokens}}
#
# item.type values seen: "agent_message" (text), "command_execution" (shell tool
# call: command + aggregated_output + exit_code), "error" (often benign config
# warnings), plus possibly "reasoning" / "file_change" / "web_search" etc.


# Substrings that mark `error` items as benign config notices, not real failures.
_BENIGN_ERROR_SUBSTR = (
    "is enabled",        # `--dangerously-bypass-*` is enabled
    "is deprecated",     # `[features].codex_hooks` is deprecated
    "bypass",            # any bypass notice
    "deprecated",        # any deprecation notice
    "fallback metadata", # unknown model name → codex uses fallback model metadata
    "not found. default",# "Model metadata for X not found. Defaulting to fallback..."
    "context budget",    # "Skill descriptions were shortened to fit the N% skills context budget"
    "shortened to fit",  # same skills-budget notice, different wording
    # Codex emits these as intermediate ``error`` events while its transport
    # retries.  They are warnings when the turn later completes and the
    # repository output validator succeeds.  A permanently failed request is
    # still caught by ``turn.failed``, a non-zero exit, timeout, or missing /
    # invalid output artifacts.
    "reconnecting...",
    "falling back from websockets to https transport",
    "stream disconnected before completion",
    "failed to refresh available models",
)


def _is_benign_error(msg: str) -> bool:
    m = (msg or "").lower()
    return any(s in m for s in _BENIGN_ERROR_SUBSTR)


def _snippet(s, n: int = 60) -> str:
    s = str(s).replace("\n", " ").strip()
    return s[:n] + ("..." if len(s) > n else "")


def _extract_err_message(raw) -> str:
    # raw may be a string (often a JSON string), a dict, or None. Try to pull
    # out the most human-readable reason from CCR/router error envelopes like:
    #   {"error":{"message":"All target providers failed.","attempts":[
    #      {"details":{"error":{"message":"You exceeded your current quota..."}}} ]}}
    if not raw:
        return ""
    if isinstance(raw, dict):
        raw = raw.get("message") or json.dumps(raw, ensure_ascii=False)
    s = str(raw)
    try:
        o = json.loads(s)
        if isinstance(o, dict):
            err = o.get("error") if isinstance(o.get("error"), dict) else o
            top = err.get("message") or o.get("message") or ""
            attempts = err.get("attempts") or o.get("attempts") or []
            detail = ""
            if isinstance(attempts, list) and attempts:
                a = attempts[0]
                d = a.get("details") or {}
                if isinstance(d.get("error"), dict):
                    detail = d["error"].get("message", "")
                detail = detail or a.get("message", "")
            if detail:
                return f"{top}: {detail}" if top else detail
            return top or s
    except Exception:
        pass
    return s


class CodexStreamState:
    """Accumulates turn/tool/token/error info while reading codex --json lines.

    Token usage is summed across every `turn.completed` event. Codex does NOT
    emit a dollar cost, so cost_usd stays None (captured only if a future build
    adds total_cost_usd to the usage event).
    """

    def __init__(self):
        self.turn = 0
        self.num_turns = 0
        self.completed_items = 0
        self.agent_messages = 0
        self.tool_calls = 0
        self.interaction_steps = 0
        self.item_counts: dict = {}
        self.tool_counts: dict = {}
        self.input_tokens = 0
        self.cached_input_tokens = 0
        self.output_tokens = 0
        self.reasoning_tokens = 0
        self.cost_usd = None
        self.last_agent_message = None
        self.errors: list = []       # all error messages (incl. benign)
        self.real_errors: list = []  # non-benign error messages
        self.is_error = False
        self.error_msg = ""
        self.completed = False
        self.duration_ms = None

    @property
    def total_tokens(self) -> int:
        return self.input_tokens + self.output_tokens

    def usage_summary(self) -> dict:
        return {
            "input_tokens": self.input_tokens,
            "cached_input_tokens": self.cached_input_tokens,
            "output_tokens": self.output_tokens,
            "reasoning_output_tokens": self.reasoning_tokens,
            "total_tokens": self.total_tokens,
        }

    def step_summary(self) -> dict:
        return {
            "turn_metric": "completed_agent_message_items",
            "turns": self.agent_messages,
            "api_turns": self.num_turns,
            "agent_messages": self.agent_messages,
            "tool_calls": self.tool_calls,
            "interaction_steps": self.interaction_steps,
            "completed_items": self.completed_items,
            "item_counts": self.item_counts,
        }

    def _complete_step(self, item_type: str, *, is_tool: bool = False) -> int:
        self.completed_items += 1
        self.item_counts[item_type] = self.item_counts.get(item_type, 0) + 1
        if item_type == "agent_message":
            self.agent_messages += 1
        if is_tool:
            self.tool_calls += 1
        if item_type == "agent_message" or is_tool:
            self.interaction_steps += 1
        return self.interaction_steps

    def feed(self, line: str, evol_id: str) -> None:
        """Process one stdout line (a JSONL event from `codex exec --json`)."""
        stripped = line.strip()
        if not stripped:
            return
        try:
            obj = json.loads(stripped)
        except Exception:
            return

        t = obj.get("type", "")
        ts = time.strftime("%H:%M:%S")

        if t == "turn.started":
            self.turn += 1
            self.num_turns = self.turn

        elif t == "turn.completed":
            self.completed = True
            self.num_turns = max(self.num_turns, self.turn)
            usage = obj.get("usage") or {}
            self.input_tokens += int(usage.get("input_tokens") or 0)
            self.cached_input_tokens += int(usage.get("cached_input_tokens") or 0)
            self.output_tokens += int(usage.get("output_tokens") or 0)
            self.reasoning_tokens += int(usage.get("reasoning_output_tokens") or 0)
            cu = usage.get("total_cost_usd") or usage.get("cost_usd") or obj.get("total_cost_usd")
            if cu is not None:
                try:
                    self.cost_usd = float(cu)
                except Exception:
                    pass

        elif t == "turn.failed":
            self.is_error = True
            self.completed = False
            msg = _extract_err_message(obj.get("error"))
            if msg and msg not in self.real_errors:
                self.real_errors.append(msg)
            if msg and not self.error_msg:
                self.error_msg = msg[:300]
            print(f"  [{ts}] {evol_id[:40]}: TURN FAILED {_snippet(msg, 140)}", flush=True)
        elif t == "error":
            msg = _extract_err_message(obj.get("message"))
            if _is_benign_error(msg):
                self.errors.append(msg)
            else:
                self.is_error = True
                if msg and msg not in self.real_errors:
                    self.real_errors.append(msg)
                if not self.error_msg:
                    self.error_msg = msg[:300]
                print(f"  [{ts}] {evol_id[:40]}: ERROR {_snippet(msg, 140)}", flush=True)
        elif t == "item.completed":
            item = obj.get("item") or {}
            itype = item.get("type", "")
            if itype == "agent_message":
                step = self._complete_step(itype)
                text = item.get("text", "") or ""
                if text:
                    self.last_agent_message = text
                    first = text.splitlines()[0][:80]
                    print(f"  [{ts}] {evol_id[:40]} s{step}: {first}", flush=True)
            elif itype == "command_execution":
                step = self._complete_step(itype, is_tool=True)
                self.tool_counts["exec"] = self.tool_counts.get("exec", 0) + 1
                snippet = _snippet(item.get("command", ""))
                ec = item.get("exit_code")
                ec_str = f" [exit={ec}]" if ec is not None else ""
                print(f"  [{ts}] {evol_id[:40]} s{step}: exec({snippet}){ec_str}", flush=True)
            elif itype == "error":
                self._complete_step(itype)
                msg = item.get("message", "") or ""
                self.errors.append(msg)
                if not _is_benign_error(msg):
                    self.real_errors.append(msg)
                    self.is_error = True
                    if not self.error_msg:
                        self.error_msg = msg[:200]
                    print(f"  [{ts}] {evol_id[:40]}: ERROR {_snippet(msg, 120)}", flush=True)
            elif itype in ("file_change", "web_search", "local_shell_call", "apply_patch"):
                step = self._complete_step(itype, is_tool=True)
                self.tool_counts[itype] = self.tool_counts.get(itype, 0) + 1
                print(f"  [{ts}] {evol_id[:40]} s{step}: {itype}", flush=True)
            else:
                self._complete_step(itype or "unknown")


# ─── Codex Invocation Helpers ────────────────────────────────────────────────


def _backend_arg_error(message: str, parser=None) -> None:
    if parser is not None:
        parser.error(message)
    raise ValueError(message)


def validate_backend_args(args, parser=None) -> None:
    """Reject mixed backend configuration instead of guessing or falling back."""
    backend = getattr(args, "backend", None)
    if backend not in BACKEND_CHOICES:
        _backend_arg_error(
            f"--backend must be one of {', '.join(BACKEND_CHOICES)}", parser
        )

    if backend == BACKEND_CODEX_SUBSCRIPTION:
        if getattr(args, "api_key", None) is not None:
            _backend_arg_error(
                "--api-key cannot be used with "
                "--backend codex-subscription",
                parser,
            )
        if getattr(args, "api_key_file", None) is not None:
            _backend_arg_error(
                "--api-key-file cannot be used with "
                "--backend codex-subscription",
                parser,
            )
        if "/" in str(getattr(args, "model", "")):
            _backend_arg_error(
                "--backend codex-subscription requires a native Codex model "
                "slug without a provider prefix",
                parser,
            )
    elif getattr(args, "codex_home", None) is not None:
        _backend_arg_error(
            "--codex-home is subscription-auth configuration and cannot be "
            "used with --backend openai-api",
            parser,
        )


def _isolated_child_env(args) -> dict[str, str]:
    """Build a child environment containing no credentials from the other backend."""
    child_env = {
        key: value
        for key, value in os.environ.items()
        if key not in _PROVIDER_ENV_VARS
    }

    if args.proxy:
        child_env["HTTPS_PROXY"] = args.proxy
        child_env["HTTP_PROXY"] = args.proxy
        child_env["NO_PROXY"] = "127.0.0.1,localhost"

    if args.backend == BACKEND_CODEX_SUBSCRIPTION and args.codex_home:
        child_env["CODEX_HOME"] = str(Path(args.codex_home).expanduser().resolve())

    return child_env


def _api_key(args) -> str:
    key = args.api_key or os.environ.get("OPENAI_API_KEY")
    configured_file = args.api_key_file or DEFAULT_API_KEY_FILE
    key_file = Path(configured_file).expanduser()
    if not key and key_file.is_file():
        key = key_file.read_text().strip()
    if not key:
        raise ValueError(
            "OpenAI-compatible API backend requires --api-key, OPENAI_API_KEY, "
            f"or --api-key-file (default: {DEFAULT_API_KEY_FILE})"
        )
    return key


def backend_label(args) -> str:
    if args.backend == BACKEND_OPENAI_API:
        return "openai-api (API key)"
    return "codex-subscription (ChatGPT auth)"


def preflight_backend(args) -> str:
    """Validate the selected backend before any Codex jobs are started."""
    validate_backend_args(args)
    if args.backend == BACKEND_OPENAI_API:
        _api_key(args)
        return "OpenAI-compatible API API credential found"

    codex_bin = args.codex_bin or shutil.which("codex") or "codex"
    child_env = _isolated_child_env(args)
    try:
        result = subprocess.run(
            [codex_bin, "login", "status"],
            cwd=str(PROJECT_ROOT),
            env=child_env,
            capture_output=True,
            text=True,
            timeout=30,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RuntimeError(f"Codex subscription auth check failed: {exc}") from exc

    status = "\n".join(x.strip() for x in (result.stdout, result.stderr) if x.strip())
    if result.returncode != 0:
        detail = status or f"exit code {result.returncode}"
        raise RuntimeError(
            "Codex subscription authentication is unavailable. Run "
            f"{codex_bin} login --device-auth with the same CODEX_HOME. "
            f"Status: {detail}"
        )
    if "chatgpt" not in status.casefold():
        raise RuntimeError(
            "Codex is authenticated, but not with ChatGPT subscription auth. "
            "Run codex logout followed by codex login --device-auth with "
            f"the same CODEX_HOME. Status: {status or 'unknown'}"
        )
    return status


def prepare_codex_invocation(args, prompt: str, last_msg_path: Path):
    validate_backend_args(args)
    child_env = _isolated_child_env(args)

    codex_bin = args.codex_bin or shutil.which("codex") or "codex"
    cmd = [
        codex_bin, "exec",
        "--json",
        "--ignore-user-config",
        "--skip-git-repo-check",
        "--output-last-message", str(last_msg_path),
    ]
    if not args.no_ephemeral:
        cmd.append("--ephemeral")
    if not args.no_bypass:
        cmd += [
            "--dangerously-bypass-approvals-and-sandbox",
            "--dangerously-bypass-hook-trust",
        ]

    model_name = args.model
    if args.backend == BACKEND_OPENAI_API:
        if "/" in model_name:
            model_name = model_name.split("/", 1)[1]
        child_env["OPENAI_API_KEY"] = _api_key(args)

    cmd += ["-m", model_name, "-C", str(PROJECT_ROOT)]

    if args.backend == BACKEND_OPENAI_API:
        cmd += [
            "-c", "model_provider=cua_see_api",
            "-c", 'model_providers.cua_see_api.name="OpenAI-compatible API"',
            "-c", 'model_providers.cua_see_api.base_url=' + json.dumps(os.environ.get('OPENAI_BASE_URL', 'https://api.openai.com/v1')),
            "-c", 'model_providers.cua_see_api.wire_api="responses"',
            "-c", 'model_providers.cua_see_api.env_key="OPENAI_API_KEY"',
        ]
    else:
        cmd += [
            "-c", "model_provider=openai",
            "-c", 'forced_login_method="chatgpt"',
        ]

    if args.reasoning_effort:
        cmd += ["-c", f'model_reasoning_effort="{args.reasoning_effort}"']

    cmd.append(prompt)
    return cmd, child_env, model_name


def run_codex_job(label: str, prompt: str, log_path: Path, last_msg_path: Path,
                  args, timeout: int) -> tuple[int, bool, CodexStreamState, str]:
    timed_out = False
    state = CodexStreamState()
    rc = -1

    with open(log_path, "w", buffering=1) as log_f:
        log_f.write(f"=== job: {label} ===\n")
        log_f.write(f"=== model: {args.model} ===\n")
        log_f.write(f"=== backend: {backend_label(args)} ===\n")
        log_f.write(f"=== started: {time.strftime('%Y-%m-%d %H:%M:%S')} ===\n\n")
        log_f.write(f"--- prompt ---\n{prompt}\n--- end prompt ---\n\n")
        log_f.flush()

        cmd, child_env, model_name = prepare_codex_invocation(args, prompt, last_msg_path)
        if args.backend == BACKEND_OPENAI_API:
            log_f.write(f"=== openai-api API backend: model={model_name} ===\n")
        else:
            log_f.write(f"=== ChatGPT subscription backend: model={model_name} ===\n")
        log_f.write(f"--- cmd ---\n{' '.join(cmd)}\n--- end cmd ---\n\n")
        log_f.flush()

        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=log_f,
            text=True,
            cwd=str(PROJECT_ROOT),
            env=child_env,
        )

        def _kill():
            nonlocal timed_out
            timed_out = True
            try:
                proc.kill()
            except Exception:
                pass

        timer = threading.Timer(timeout, _kill) if timeout and timeout > 0 else None
        if timer:
            timer.start()
        ts_start = time.time()
        try:
            for line in proc.stdout:
                log_f.write(line)
                state.feed(line, label)
            rc = proc.wait()
        finally:
            if timer:
                timer.cancel()

        state.duration_ms = int((time.time() - ts_start) * 1000)
        elapsed = state.duration_ms // 1000
        if timed_out:
            log_f.write(f"\n\n=== TIMEOUT ({timeout}s) ===\n")
            print(f"  [!] {label[:40]}: TIMEOUT after {elapsed}s", flush=True)
        log_f.write(f"\n\n=== exit_code: {rc} ===\n")
        log_f.write(f"=== finished: {time.strftime('%Y-%m-%d %H:%M:%S')} ===\n")
        meta = []
        if state.interaction_steps:
            meta.append(
                f"steps: {state.interaction_steps}"
                f" (messages={state.agent_messages} tools={state.tool_calls}"
                f" api_turns={state.num_turns})"
            )
        elif state.num_turns:
            meta.append(f"api_turns: {state.num_turns}")
        if state.duration_ms is not None:
            meta.append(f"dur: {state.duration_ms}ms")
        if state.total_tokens:
            meta.append(
                f"tokens: {state.total_tokens}"
                f" (in={state.input_tokens} out={state.output_tokens}"
                f" cache={state.cached_input_tokens} reason={state.reasoning_tokens})"
            )
        if state.cost_usd is not None:
            meta.append(f"cost: ${state.cost_usd:.4f}")
        if meta:
            log_f.write(f"=== {', '.join(meta)} ===\n")

    last_error = state.error_msg
    if not last_error:
        try:
            lines = [
                l for l in log_path.read_text().splitlines()
                if l.strip() and not l.startswith("===") and not l.startswith("{") and not l.startswith("---")
            ]
            if lines:
                last_error = lines[-1].strip()[:120]
        except Exception:
            pass

    return rc, timed_out, state, last_error


# ─── Planner / Dispatch Prompts ──────────────────────────────────────────────


def build_planner_prompt(args, manifest_path: Path, dispatch_path: Path) -> str:
    lines = [
        "STEP 0 (mandatory): Read the full diagnostic batch planner skill guide first:",
        "  cat .agents/skills/diagnostic-batch-planner/SKILL.md",
        "Then run exactly one batch-planning pass. Do not write evolved tasks.",
        "",
        "Inputs:",
        f"  round = {args.round}",
        f"  traj_dir = {args.traj_dir}",
        f"  agent_id = {args.agent_id or Path(parse_traj_dir(args.traj_dir)[1].rstrip('/')).name}",
        f"  eval_model_id = {args.eval_model_id or 'unknown'}",
        f"  output_root = {args.task_evolution_dir}",
        f"  candidate_manifest_json = {manifest_path}",
        f"  dispatch_jsonl = {dispatch_path}",
        "  dispatch_scope = all candidates",
        f"  runner_job_limit = {args.n if args.n is not None else 'all pending'}",
        f"  min_score = {args.min_score}",
        f"  max_steps = {args.max_steps}",
        f"  pass_threshold = {args.pass_threshold}",
        f"  fail_threshold = {args.fail_threshold}",
        f"  feature_taxonomy_dir = {args.feature_taxonomy_dir}",
    ]
    if args.previous_rounds:
        lines.append(f"  previous_rounds = {json.dumps(args.previous_rounds, ensure_ascii=False)}")
    if args.software_scope:
        lines.append(f"  software_scope = {args.software_scope}")
    if args.coverage_report:
        lines.append(f"  coverage_report = {args.coverage_report}")
    lines += [
        "",
        "Write required artifacts under:",
        f"  {Path(args.task_evolution_dir) / args.round}",
        "",
        "Required outputs:",
        "  batch_summary.json",
        "  capability_report.md",
        "  batch_plan.json",
        "  observations.jsonl",
        "  dispatch.jsonl",
        "",
        "Dispatch constraints:",
        "  Use only source tasks listed in candidate_manifest_json.candidates.",
        "  candidate score is max(terminal_score, all successful per-step checkpoint scores);",
        "  score_source states whether the maximum came from a checkpoint, terminal result, or both.",
        "  Treat probe_health=all_failed or empty as censored/confounded measurement evidence,",
        "  never as a clean fail and never as justification for probe_direction=downward.",
        "  Write exactly one dispatch row for every candidate_manifest_json candidate.",
        "  runner_job_limit controls only this runner invocation and must not reduce dispatch rows.",
        "  Every dispatch row must include round, job_id, source_task_id, task_path, diagnostic_goal,",
        "  primary_dimension, target_intensity, control_dimensions, confound_limits, and rationale.",
        "  task_path values are OW-local absolute trajectory paths from candidate_manifest_json.",
    ]
    return "\n".join(lines)


def build_task_prompt(dispatch_row_path: Path, dispatch_row: dict, args, out_dir: Path) -> str:
    source_task_id = dispatch_source_task_id(dispatch_row)
    validation_cmd = (
        "PYTHONPATH=scripts python3 -c \"from pathlib import Path; "
        "from diagnostic_output_validation import validate_output_dir; "
        f"status, errors = validate_output_dir(Path({str(out_dir)!r})); "
        "print(status, errors); raise SystemExit(1 if errors else 0)\""
    )
    lines = [
        "STEP 0 (mandatory): Read the full diagnostic task evolver skill guide first:",
        "  cat .agents/skills/diagnostic-task-evolver/SKILL.md",
        "Also read the required profile schema:",
        "  cat .agents/skills/diagnostic-task-evolver/references/profile-schema.md",
        "Then follow it for exactly one dispatch row. Do not redesign the batch plan.",
        "",
        "Inputs:",
        f"  dispatch_row_json = {dispatch_row_path}",
        f"  traj_dir = {args.traj_dir}",
        f"  task_path = {dispatch_row.get('task_path', '')}",
        f"  round = {args.round}",
        f"  source_task_id = {source_task_id}",
        f"  max_steps = {args.max_steps}",
        f"  feature_taxonomy_dir = {args.feature_taxonomy_dir}",
        f"  output_dir = {out_dir}",
        "",
        "Required outputs in output_dir:",
        "  evolved_task.json, capability_profile.json, analysis.md, task_card.json",
        "  Use rejected_task.json only for corrupt/missing source records.",
        "",
        "Schema guardrail (mandatory):",
        "  diagnostic_design.selected_candidate_id is a string such as C1.",
        "  Keep selected_candidate_id and candidate_id OUTSIDE diagnostic_design.selection_scores.",
        "  selection_scores may contain score_scale='0-5' plus numeric 0-5 score fields only.",
        "  Example: diagnostic_design = {selected_candidate_id: 'C1',",
        "           selection_scores: {score_scale: '0-5', dispatch_alignment: 5.0, final_score: 4.9}}.",
        "",
        "Use the OW-local absolute task_path from the dispatch row as the trajectory evidence path.",
        "Inspect the canonical source evaluator before evolving. For an infeasible source, preserve",
        "the lineage and perform feasibility_repair into the nearest supported, state-changing,",
        "verifiable task in the same software; never merely report infeasibility.",
        "Keep the primary capability diagnostic clean and obey dispatch confound limits.",
        "Before claiming completion, run the project's semantic output validator (JSON parsing alone is insufficient):",
        f"  {validation_cmd}",
        "If it fails, repair the artifacts and rerun it until it exits 0.",
    ]
    return "\n".join(lines)


def write_candidate_manifest(manifest: dict, dispatch_path: Path) -> Path:
    diag_dir = dispatch_path.parent
    diag_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = diag_dir / "candidate_manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False))
    return manifest_path


def load_dispatch_rows(dispatch_path: Path) -> list[dict]:
    rows = []
    for line_no, line in enumerate(dispatch_path.read_text().splitlines(), 1):
        stripped = line.strip()
        if not stripped:
            continue
        try:
            row = json.loads(stripped)
        except json.JSONDecodeError as e:
            raise ValueError(f"{dispatch_path}:{line_no}: invalid JSON: {e}") from e
        row.setdefault("_dispatch_line", line_no)
        rows.append(row)
    return rows


def validate_and_normalize_dispatch_rows(rows: list[dict], manifest: dict, args) -> list[dict]:
    candidate_by_id = manifest_candidate_map(manifest)
    candidate_ids = set(candidate_by_id)
    seen = set()

    normalized = []
    for idx, row in enumerate(rows, 1):
        source_id = dispatch_source_task_id(row)
        if source_id not in candidate_ids:
            raise ValueError(
                f"dispatch row {idx} source_task_id={source_id!r} is not in candidate manifest"
            )
        if source_id in seen:
            raise ValueError(f"dispatch source_task_id {source_id!r} appears more than once")
        seen.add(source_id)

        candidate = candidate_by_id[source_id]
        row = dict(row)
        row["source_task_id"] = source_id
        row["task_path"] = candidate["task_path"]
        if candidate.get("source_task_path"):
            row["source_task_path"] = candidate["source_task_path"]
        if candidate.get("software"):
            planned_software = normalize_software(row.get("software"))
            source_software = normalize_software(candidate["software"])
            if planned_software and planned_software != source_software:
                raise ValueError(
                    f"dispatch row {idx} source_task_id={source_id!r} "
                    f"software={planned_software!r} disagrees with canonical "
                    f"source software={source_software!r}"
                )
            row["software"] = source_software
        if candidate.get("related_apps") and not row.get("related_apps"):
            row["related_apps"] = candidate["related_apps"]
        normalized.append(row)

    if len(normalized) != len(candidate_ids):
        missing = sorted(candidate_ids - seen)
        sample = ", ".join(missing[:3])
        suffix = "..." if len(missing) > 3 else ""
        raise ValueError(
            f"incomplete dispatch: found {len(normalized)} rows for {len(candidate_ids)} "
            f"candidates; missing {len(missing)} source tasks ({sample}{suffix})"
        )

    return normalized


def write_dispatch_row_file(row: dict, idx: int, args, dispatch_path: Path) -> Path:
    row_dir = dispatch_path.parent / "dispatch_rows"
    row_dir.mkdir(parents=True, exist_ok=True)
    row_path = row_dir / f"{dispatch_job_id(row, idx)}.json"
    row_path.write_text(json.dumps(row, indent=2, ensure_ascii=False))
    return row_path


# ─── Single Dispatch Runner ──────────────────────────────────────────────────


def build_prompt(task_id: str, traj_dir: str, round_param: str,
                 coverage_report: str | None) -> str:
    """Legacy prompt builder retained for compatibility with external imports."""
    lines = [
        "STEP 0 (mandatory): Read the full skill guide first:",
        "  cat .agents/skills/task-evolver/SKILL.md",
        "Then follow its Single Mode workflow exactly to evolve the OSWorld task below.",
        "",
        "Inputs (key=value):",
        f"  task_id = {task_id}",
        f"  traj_dir = {traj_dir}",
        f"  round = {round_param}",
        "  mode = single",
    ]
    if coverage_report:
        lines.append(f"  coverage_report = {coverage_report}")
    lines += [
        "",
        "Execute Phase 0→1→2→3→4→5 as defined in the skill guide for this one task.",
        "Phase 2 requires ALL four data sources: traj.json, checkpoints.jsonl, snapshot_step_*.json, screenshots.",
        "Phase 5 output: evolve_diagnose/<evol_id>/evolved_task.json must contain a complete, natural-language 'instruction' field (not a placeholder).",
    ]
    return "\n".join(lines)


def _result_dict(task_id, evol_id, success, log_path, returncode, state,
                 error=None, last_error=""):
    """Build a uniform result dict (incl. token usage) for the run summary."""
    d = {
        "task_id": task_id,
        "evol_id": evol_id,
        "success": success,
        "log": str(log_path),
        "returncode": returncode,
        "turns": state.agent_messages,
        "api_turns": state.num_turns,
        "agent_messages": state.agent_messages,
        "tool_calls": state.tool_calls,
        "interaction_steps": state.interaction_steps,
        "completed_items": state.completed_items,
        "item_counts": state.item_counts,
        "cost_usd": state.cost_usd,
        "tools": state.tool_counts,
        "input_tokens": state.input_tokens,
        "cached_input_tokens": state.cached_input_tokens,
        "output_tokens": state.output_tokens,
        "reasoning_tokens": state.reasoning_tokens,
        "total_tokens": state.total_tokens,
        "last_error": last_error,
    }
    if error is not None:
        d["error"] = error
    return d


def run_one_dispatch(dispatch_row: dict, idx: int, dispatch_path: Path,
                     progress: Progress, args) -> dict:
    """Run `codex exec` for one dispatch row."""
    task_id = dispatch_source_task_id(dispatch_row)
    evol_id = output_dir_for_dispatch(dispatch_row, args).name
    out_dir = output_dir_for_dispatch(dispatch_row, args)
    out_dir.mkdir(parents=True, exist_ok=True)
    log_path = out_dir / "evolve.log"
    last_msg_path = out_dir / "last_message.txt"
    dispatch_row_path = write_dispatch_row_file(dispatch_row, idx, args, dispatch_path)
    prompt = build_task_prompt(dispatch_row_path, dispatch_row, args, out_dir)

    # Stagger process starts
    global _start_counter
    with _start_lock:
        delay = _start_counter * args.stagger
        _start_counter += 1
    if delay:
        time.sleep(delay)

    progress.start_task(task_id)

    state = CodexStreamState()

    try:
        rc, timed_out, state, last_error = run_codex_job(
            evol_id, prompt, log_path, last_msg_path, args, args.timeout
        )

        output_status, validation_errors = validate_output_dir(out_dir)
        stats = {
            "task_id": task_id,
            "evol_id": evol_id,
            "job_id": dispatch_row.get("job_id"),
            "dispatch_row": str(dispatch_row_path),
            "model": args.model,
            "backend": args.backend,
            **state.step_summary(),
            "duration_ms": state.duration_ms,
            "usage": state.usage_summary(),
            "cost_usd": round(state.cost_usd, 4) if state.cost_usd else None,
            "tools": state.tool_counts,
            "errors": state.errors,
            "timed_out": timed_out,
            "exit_code": rc if not timed_out else -1,
            "is_error": state.is_error,
            "error_msg": state.error_msg,
            "output_validation": {
                "status": output_status,
                "errors": validation_errors,
            },
            "finished_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        }
        (out_dir / "stats.json").write_text(json.dumps(stats, indent=2, ensure_ascii=False))

        if timed_out:
            progress.finish_task(task_id, success=False)
            return _result_dict(task_id, evol_id, False, log_path, -1, state,
                                error="timeout", last_error=last_error)

        output_valid = not validation_errors and output_status in {"evolved", "rejected"}
        success = rc == 0 and output_valid and not state.is_error
        progress.finish_task(task_id, success)
        failure_error = None
        failure_detail = last_error
        if not output_valid:
            failure_error = "output_validation_failed"
            failure_detail = "; ".join(validation_errors) or f"unexpected output status: {output_status}"
        return _result_dict(task_id, evol_id, success, log_path, rc, state,
                            error=failure_error if not success and failure_error else None,
                            last_error=failure_detail if not success else "")

    except Exception as e:
        with open(log_path, "a") as log_f:
            log_f.write(f"\n\n=== ERROR: {e} ===\n")
        progress.finish_task(task_id, success=False)
        return _result_dict(task_id, evol_id, False, log_path, -1, state,
                            error=str(e), last_error=str(e))


def run_batch_planner(manifest: dict, dispatch_path: Path, args) -> dict:
    manifest_path = write_candidate_manifest(manifest, dispatch_path)
    diag_dir = dispatch_path.parent
    log_path = diag_dir / "planner.log"
    last_msg_path = diag_dir / "planner_last_message.txt"
    prompt = build_planner_prompt(args, manifest_path, dispatch_path)

    print(f"\nRunning diagnostic-batch-planner -> {dispatch_path}")
    rc, timed_out, state, last_error = run_codex_job(
        "diagnostic-batch-planner", prompt, log_path, last_msg_path, args, args.planner_timeout
    )

    stats = {
        "round": args.round,
        "candidate_manifest": str(manifest_path),
        "dispatch_file": str(dispatch_path),
        "model": args.model,
        "backend": args.backend,
        **state.step_summary(),
        "duration_ms": state.duration_ms,
        "usage": state.usage_summary(),
        "cost_usd": round(state.cost_usd, 4) if state.cost_usd else None,
        "tools": state.tool_counts,
        "errors": state.errors,
        "timed_out": timed_out,
        "exit_code": rc if not timed_out else -1,
        "is_error": state.is_error,
        "error_msg": state.error_msg,
        "finished_at": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    (diag_dir / "planner_stats.json").write_text(json.dumps(stats, indent=2, ensure_ascii=False))

    required_outputs = [
        diag_dir / "batch_summary.json",
        diag_dir / "capability_report.md",
        diag_dir / "batch_plan.json",
        diag_dir / "observations.jsonl",
        dispatch_path,
    ]
    missing_outputs = [str(p) for p in required_outputs if not p.exists() or p.stat().st_size == 0]
    success = (
        not timed_out
        and rc == 0
        and not missing_outputs
        and not state.is_error
    )
    if success:
        backfill_batch_action_observations(diag_dir)
    return {
        "success": success,
        "log": str(log_path),
        "returncode": rc if not timed_out else -1,
        "turns": state.agent_messages,
        "api_turns": state.num_turns,
        "agent_messages": state.agent_messages,
        "tool_calls": state.tool_calls,
        "interaction_steps": state.interaction_steps,
        "cost_usd": state.cost_usd,
        "input_tokens": state.input_tokens,
        "cached_input_tokens": state.cached_input_tokens,
        "output_tokens": state.output_tokens,
        "reasoning_tokens": state.reasoning_tokens,
        "total_tokens": state.total_tokens,
        "last_error": last_error if not success else "",
        "error": "timeout" if timed_out else None,
        "missing_outputs": missing_outputs,
    }


def backfill_batch_action_observations(diag_dir: Path) -> None:
    script = PROJECT_ROOT / "scripts" / "backfill_diagnostic_action_observations.py"
    observations = diag_dir / "observations.jsonl"
    summary = diag_dir / "batch_summary.json"
    if not script.is_file() or not observations.is_file():
        return
    result = subprocess.run(
        [
            sys.executable,
            str(script),
            "--observations",
            str(observations),
            "--batch-summary",
            str(summary),
        ],
        cwd=str(PROJECT_ROOT),
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        print(f"  action observation backfill: warning ({result.stderr.strip()[:240]})")
        return
    try:
        action_summary = json.loads(result.stdout)
        available = action_summary.get("trajectories_with_available_trace", 0)
        total = action_summary.get("trajectory_count", 0)
        print(f"  action observation backfill: {available}/{total} trajectories")
    except json.JSONDecodeError:
        print("  action observation backfill: done")


# ─── Main ─────────────────────────────────────────────────────────────────────


def main() -> int:
    args = parse_args()
    server, remote_path = parse_traj_dir(args.traj_dir)
    round_num_from_id(args.round)
    dispatch_path = default_dispatch_path(args)

    print(f"Scanning {args.traj_dir} ...")
    records = scan_traj_dir(server, remote_path)
    print(f"  Found {len(records)} task directories with valid trajectories")

    candidates = [
        r for r in records
        if r["score"] >= args.min_score and r["n_steps"] <= args.max_steps
    ]
    print(f"  After filter (score>={args.min_score}, steps<={args.max_steps}): {len(candidates)}")

    candidates.sort(key=lambda r: (-r["score"], r["n_steps"]))
    manifest = build_candidate_manifest(records, candidates, args)

    if not args.reuse_dispatch and not candidates:
        print("No candidate tasks for planner. Done.")
        return 0

    codex_bin = args.codex_bin or shutil.which("codex") or "codex"
    print(f"\nCodex binary: {codex_bin}")
    actual_model_disp = args.model
    if args.backend == BACKEND_OPENAI_API and "/" in actual_model_disp:
        actual_model_disp = actual_model_disp.split("/", 1)[1]
    print(f"Backend: {backend_label(args)}")
    print(f"Model: {actual_model_disp}")
    print(f"Dispatch file: {dispatch_path}")

    if args.dry_run:
        print("\n[dry-run] Full filtered candidate pool for planner:")
        for i, r in enumerate(candidates, 1):
            evol_id = derive_evol_id(r["task_id"], args.round)
            print(f"  {i:3d}. [{r['score']:.2f}|{r['n_steps']:3d}steps] {r['task_id']}")
            print(f"       -> {evol_id}")
        if args.n is not None:
            print(f"\n[dry-run] Runner job limit={args.n}; planner dispatch remains {len(candidates)} rows")
        if args.reuse_dispatch and dispatch_path.exists():
            rows = validate_and_normalize_dispatch_rows(load_dispatch_rows(dispatch_path), manifest, args)
            print(f"\n[dry-run] Would reuse {len(rows)} dispatch rows from {dispatch_path}")
        else:
            print("\n[dry-run] Would run diagnostic-batch-planner, then parallel diagnostic-task-evolver.")
        return 0

    try:
        auth_status = preflight_backend(args)
    except (OSError, RuntimeError, ValueError) as exc:
        print(f"\nBackend preflight failed: {exc}", file=sys.stderr)
        return 2
    print(f"Backend preflight: {auth_status}")

    planner_result = None
    if args.reuse_dispatch:
        if not dispatch_path.exists():
            raise FileNotFoundError(f"--reuse-dispatch requested but {dispatch_path} does not exist")
        print(f"\nReusing existing dispatch: {dispatch_path}")
        backfill_batch_action_observations(dispatch_path.parent)
    else:
        planner_result = run_batch_planner(manifest, dispatch_path, args)
        if not planner_result["success"]:
            print("\nBatch planner failed.")
            print(f"  log: {planner_result['log']}")
            if planner_result.get("missing_outputs"):
                print("  missing outputs:")
                for p in planner_result["missing_outputs"]:
                    print(f"    - {p}")
            if planner_result.get("last_error"):
                print(f"  > {planner_result['last_error']}")
            return 1

    if args.planner_only:
        print(f"\nPlanner complete. Dispatch: {dispatch_path}")
        return 0

    dispatch_rows = validate_and_normalize_dispatch_rows(load_dispatch_rows(dispatch_path), manifest, args)
    print(f"\nLoaded {len(dispatch_rows)} dispatch rows")

    if not args.rerun_existing:
        before = len(dispatch_rows)
        dispatch_rows = [r for r in dispatch_rows if not dispatch_completed(r, args)]
        print(f"  Skip already completed dispatch rows: {before - len(dispatch_rows)} skipped -> {len(dispatch_rows)} remaining")

    pending_count = len(dispatch_rows)
    if args.n is not None and pending_count > args.n:
        dispatch_rows = dispatch_rows[:args.n]
        print(f"  Run limit --n={args.n}: selected {len(dispatch_rows)} of {pending_count} pending dispatch rows")

    if not dispatch_rows:
        print("No dispatch rows to evolve. Done.")
        return 0

    print(f"Will run {len(dispatch_rows)} dispatch rows (concurrency={args.concurrency}):\n")
    for i, row in enumerate(dispatch_rows, 1):
        task_id = dispatch_source_task_id(row)
        out_dir = output_dir_for_dispatch(row, args)
        primary = row.get("primary_dimension", "?")
        intensity = row.get("target_intensity", "?")
        print(f"  {i:3d}. {row.get('job_id', f'row-{i}')} {task_id}")
        print(f"       -> {out_dir} [{primary}:{intensity}]")

    print(f"\nStarting {len(dispatch_rows)} dispatch rows with concurrency={args.concurrency} ...\n")

    progress = Progress(len(dispatch_rows), args.concurrency)
    results = []

    with ThreadPoolExecutor(max_workers=args.concurrency) as executor:
        futures = {
            executor.submit(run_one_dispatch, row, idx, dispatch_path, progress, args): row
            for idx, row in enumerate(dispatch_rows, 1)
        }
        for future in as_completed(futures):
            results.append(future.result())

    progress.finish_all()

    # Summary
    ok = [r for r in results if r["success"]]
    failed = [r for r in results if not r["success"]]

    total_cost = sum(r["cost_usd"] for r in results if r.get("cost_usd"))
    total_messages = sum(r.get("agent_messages", 0) for r in results)
    total_steps = sum(r.get("interaction_steps", 0) for r in results)
    total_tools = sum(r.get("tool_calls", 0) for r in results)
    total_in = sum(r.get("input_tokens", 0) for r in results)
    total_out = sum(r.get("output_tokens", 0) for r in results)
    total_cache = sum(r.get("cached_input_tokens", 0) for r in results)
    total_reason = sum(r.get("reasoning_tokens", 0) for r in results)
    total_tok = total_in + total_out
    ran = [r for r in results if r.get("interaction_steps")]

    print(f"\n{'=' * 60}")
    print(f"Diagnostic Task Evolution Parallel Run (Codex) Complete")
    print(f"{'=' * 60}")
    if planner_result:
        print(
            f"  Planner:      ok ({planner_result.get('interaction_steps', 0)} steps, "
            f"{planner_result.get('agent_messages', 0)} messages)"
        )
    print(f"  Dispatch:     {dispatch_path}")
    print(f"  Total:        {len(results)}")
    print(f"  Success:      {len(ok)}")
    print(f"  Failed:       {len(failed)}")
    if total_steps:
        print(f"  Agent msgs:   {total_messages}")
        print(f"  Tool calls:   {total_tools}")
        print(f"  Total steps:  {total_steps}")
    if total_tok:
        print(f"  Total tokens: {total_tok} (in={total_in} out={total_out} cache={total_cache} reason={total_reason})")
    if total_cost:
        print(f"  Total cost:   ${total_cost:.3f}")
    if ran:
        print(f"  Avg steps:    {total_steps / len(ran):.1f} / task")
        if total_tok:
            print(f"  Avg tokens:   {total_tok / len(ran):.0f} / task")

    if ok:
        print(f"\nSucceeded:")
        for r in sorted(ok, key=lambda x: x["evol_id"]):
            steps_str = f"  {r.get('interaction_steps', 0)}steps" if r.get("interaction_steps") else ""
            messages_str = f"/{r.get('agent_messages', 0)}msg" if r.get("agent_messages") else ""
            tok_str = f"  {r.get('total_tokens', 0)}tok" if r.get("total_tokens") else ""
            cost_str = f"  ${r['cost_usd']:.3f}" if r.get("cost_usd") else ""
            print(f"  ok {r['evol_id']}{steps_str}{messages_str}{tok_str}{cost_str}")
            print(f"      dir:   {Path(r['log']).parent}")
            print(f"      stats: {Path(r['log']).parent / 'stats.json'}")

    if failed:
        print(f"\nFailed:")
        for r in sorted(failed, key=lambda x: x["evol_id"]):
            err = r.get("error", f"exit={r['returncode']}")
            print(f"  X {r['evol_id']}  ({err})")
            if r.get("last_error"):
                print(f"      > {r['last_error']}")
            print(f"      log: {r['log']}")

    print(f"\nLogs:  {args.task_evolution_dir}/<evol_id>/evolve.log")
    print(f"Stats: {args.task_evolution_dir}/<evol_id>/stats.json")
    print(f"{'=' * 60}")
    return 0 if not failed else 1


if __name__ == "__main__":
    raise SystemExit(main())
