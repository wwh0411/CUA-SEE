#!/usr/bin/env python3
"""Evolve existing state-hook verifiers with one Codex session per task.

The runner owns deterministic batch concerns: task discovery, schema resolution,
source-verifier lookup, output paths, backend isolation, concurrency, retries,
resume, and summary statistics.  The ``verifier-evolver`` skill owns exactly one
task and never scans a batch.

Both legacy ``task_evolution`` and diagnostic ``evolve_diagnose`` task JSONs are
supported. Diagnostic tasks use ``evaluator.requirements`` as their authoritative
checkpoint contract. Evolution always requires an existing source verifier. A
missing source produces a structured per-task error without launching Codex;
bootstrap the round-0 verifier and rerun to repair it.

Examples:
    # Diagnostic layout shorthand. This infers the task, source-verifier, and
    # output roots from the agent and evolution round.
    python3 scripts/run_verifier_evolver_parallel_codex.py \
        --agent gemini --round e1 --concurrency 10 --n 30 \
        --backend codex-subscription --codex-home /path/to/codex-auth \
        --reasoning-effort high --proxy http://127.0.0.1:7890

    # OpenAI-compatible API API backend
    python3 scripts/run_verifier_evolver_parallel_codex.py \
        --task-root evolve_diagnose --round e1 --concurrency 3 --n 5 \
        --backend openai-api --model gpt-5.5 --reasoning-effort high \
        --proxy http://127.0.0.1:7890

    # ChatGPT subscription backend
    python3 scripts/run_verifier_evolver_parallel_codex.py \
        --task-root evolve_diagnose --round e1 --concurrency 3 --n 5 \
        --backend codex-subscription --codex-home /path/to/codex-auth \
        --model gpt-5.5 --reasoning-effort high \
        --proxy http://127.0.0.1:7890

    # Legacy round, with previous-rollout evidence
    python3 scripts/run_verifier_evolver_parallel_codex.py \
        --task-root task_evolution --round e4 \
        --traj-dir local_traj/round3 --backend codex-subscription
"""

from __future__ import annotations

import argparse
import ast
import json
import os
import re
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict, dataclass
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any


PROJECT_ROOT = Path(__file__).resolve().parent.parent
SCRIPT_DIR = Path(__file__).resolve().parent
# ``python3 scripts/<runner>.py`` puts ``scripts/`` on sys.path, not the
# repository root. Final validation imports ``state_hooks`` dynamically, so
# make that import independent of the caller's PYTHONPATH/current directory.
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

# Reuse the already-tested backend isolation, subscription preflight, Codex
# invocation builder, JSONL parser, and token accounting from the task runner.
import run_task_evolver_parallel_codex as codex_runtime  # noqa: E402


RESULT_FILENAME = "evolution_result.json"
REPORT_FILENAME = "evolution_report.md"
VERIFIER_FILENAME = "01_verifier.py"
STATUS_FILENAME = "_verifier_evolver_status.json"
SUMMARY_FILENAME = "_verifier_evolver_summary.json"

_TASK_ID_RE = re.compile(r"^TASK_ID\s*=\s*['\"](.+?)['\"]", re.MULTILINE)
_ROUND_RE = re.compile(r"e([1-9]\d*)$")
_AGENT_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*$")
_AGENT_PREFIXED_UUID_ROUND_RE = re.compile(
    r"^[A-Za-z0-9_]+-([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-"
    r"[0-9a-f]{4}-[0-9a-f]{12}-e[1-9]\d*)$",
    re.IGNORECASE,
)
_status_lock = threading.Lock()
_start_lock = threading.Lock()
_start_counter = 0


@dataclass(frozen=True)
class TaskSpec:
    task_json: str
    task_id: str
    source_task_id: str
    source_instruction: str
    instruction: str
    software: str
    round: str
    requirements: tuple[str, ...]
    source_verifier_path: str | None
    source_evaluator_path: str | None
    source_lookup: str
    output_dir: str


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    inputs = p.add_argument_group("task inputs")
    inputs.add_argument(
        "--agent",
        default=None,
        help=(
            "Diagnostic agent shorthand, for example gemini. Unless explicitly "
            "overridden, derives --task-root as evolve_diagnose/<agent>/<round>/tasks, "
            "--diagnostic-runs-root as state_hooks/synthesis_diagnose/<agent>, and "
            "--out-root as <diagnostic-runs-root>/runs_rN."
        ),
    )
    inputs.add_argument(
        "--task-root",
        default=None,
        help=(
            "Root containing <task-id>-eN/evolved_task.json. Defaults to "
            "evolve_diagnose, or evolve_diagnose/<agent>/<round>/tasks with --agent."
        ),
    )
    inputs.add_argument(
        "--task-json",
        action="append",
        default=[],
        help="Explicit evolved_task.json; repeatable. Overrides --task-root discovery.",
    )
    inputs.add_argument("--round", required=True, help="Target round in eN form, e.g. e1 or e4")
    inputs.add_argument(
        "--traj-dir",
        default=None,
        help="Previous-version rollout root passed to each single-task skill invocation",
    )
    inputs.add_argument(
        "--source-runs-root",
        default="state_hooks/synthesis",
        help="Root containing runs/ and runs_rN/ source verifiers",
    )
    inputs.add_argument(
        "--diagnostic-runs-root",
        default=None,
        help=(
            "Root containing diagnostic runs_r0, runs_r1, ... verifier generations "
            "(default: state_hooks/synthesis_diagnose, or its <agent> child with --agent)"
        ),
    )
    inputs.add_argument(
        "--source-evaluators-root",
        default="evaluation_examples/examples",
        help="Round-0 OSWorld task/evaluator JSON root",
    )
    inputs.add_argument(
        "--out-root",
        default=None,
        help=(
            "Output root override. Defaults to synthesis_diagnose/runs_rN for "
            "evolve_diagnose and synthesis/runs_rN for legacy task_evolution."
        ),
    )
    inputs.add_argument("--software", default=None, help="Only process this canonical software")
    inputs.add_argument(
        "--task-id", action="append", default=[], help="Only process this exact task id; repeatable"
    )
    inputs.add_argument("--n", type=int, default=None, help="Maximum pending tasks to run")

    execution = p.add_argument_group("Codex execution")
    execution.add_argument("--concurrency", type=int, default=3)
    execution.add_argument("--model", default="gpt-5.5")
    execution.add_argument("--codex-bin", default=None)
    execution.add_argument(
        "--backend",
        choices=codex_runtime.BACKEND_CHOICES,
        default=codex_runtime.BACKEND_OPENAI_API,
        help="openai-api uses an API key; codex-subscription uses saved ChatGPT auth",
    )
    execution.add_argument("--codex-home", default=None)
    execution.add_argument("--proxy", default=None)
    execution.add_argument(
        "--reasoning-effort", choices=("low", "medium", "high", "xhigh"), default=None
    )
    execution.add_argument("--timeout", type=int, default=2700, help="Per attempt timeout in seconds")
    execution.add_argument("--stagger", type=float, default=2.0)
    execution.add_argument("--api-retries", type=int, default=2)
    execution.add_argument("--retry-backoff", type=float, default=30.0)
    execution.add_argument("--no-ephemeral", action="store_true")
    execution.add_argument("--no-bypass", action="store_true")
    execution.add_argument("--api-key", default=None)
    execution.add_argument(
        "--api-key-file",
        default=None,
        help=f"Fallback key file (default: {codex_runtime.DEFAULT_API_KEY_FILE})",
    )
    execution.add_argument("--force", action="store_true")
    execution.add_argument("--retry-failed", action="store_true")
    execution.add_argument("--dry-run", action="store_true")
    return p


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = build_parser()
    args = p.parse_args(argv)
    if not _ROUND_RE.fullmatch(args.round):
        p.error("--round must use eN form, for example e4")
    if args.agent:
        args.agent = args.agent.strip().casefold()
        if not _AGENT_RE.fullmatch(args.agent):
            p.error("--agent must be a simple directory name using letters, numbers, _ or -")
        if args.task_root is None:
            args.task_root = str(Path("evolve_diagnose") / args.agent / args.round / "tasks")
        if args.diagnostic_runs_root is None:
            args.diagnostic_runs_root = str(
                Path("state_hooks/synthesis_diagnose") / args.agent
            )
        if args.out_root is None:
            round_num = int(args.round[1:])
            args.out_root = str(Path(args.diagnostic_runs_root) / f"runs_r{round_num}")
    else:
        if args.task_root is None:
            args.task_root = "evolve_diagnose"
        if args.diagnostic_runs_root is None:
            args.diagnostic_runs_root = "state_hooks/synthesis_diagnose"
    if args.concurrency < 1:
        p.error("--concurrency must be at least 1")
    if args.n is not None and args.n < 1:
        p.error("--n must be at least 1")
    if args.api_retries < 0:
        p.error("--api-retries cannot be negative")
    if args.timeout < 0 or args.stagger < 0 or args.retry_backoff < 0:
        p.error("timeout, stagger, and retry-backoff cannot be negative")
    codex_runtime.validate_backend_args(args, parser=p)
    return args


def abs_path(value: str | Path) -> Path:
    p = Path(value).expanduser()
    return p if p.is_absolute() else PROJECT_ROOT / p


def normalize_software(value: Any) -> str:
    text = str(value or "").strip().casefold().replace("-", "_").replace(" ", "_")
    aliases = {
        "libreofficecalc": "libreoffice_calc",
        "libreofficewriter": "libreoffice_writer",
        "libreofficeimpress": "libreoffice_impress",
        "vs_code": "vscode",
    }
    text = aliases.get(text, text)
    while "__" in text:
        text = text.replace("__", "_")
    return text


def task_round(task: dict, task_id: str) -> str:
    candidates = [
        (task.get("diagnostic_design") or {}).get("round"),
        (task.get("capability_profile") or {}).get("round"),
    ]
    for value in candidates:
        if isinstance(value, str) and _ROUND_RE.fullmatch(value):
            return value
    match = re.search(r"-(e[1-9]\d*)$", task_id)
    return match.group(1) if match else ""


def task_software(task: dict) -> str:
    profile = task.get("capability_profile") or {}
    candidates: list[Any] = [profile.get("software")]
    related = task.get("related_apps") or []
    if isinstance(related, list):
        candidates.extend(related)
    snapshot = task.get("snapshot")
    if snapshot != "base_setup":
        candidates.append(snapshot)
    for value in candidates:
        sw = normalize_software(value)
        if sw and sw != "base_setup":
            return sw
    return ""


def authoritative_requirements(task: dict) -> tuple[str, ...]:
    evaluator = task.get("evaluator") or {}
    raw = evaluator.get("requirements") if isinstance(evaluator, dict) else None
    if isinstance(raw, list):
        cleaned = tuple(str(x).strip() for x in raw if str(x).strip())
        if cleaned:
            return cleaned
    legacy = task.get("evolution_analysis") or {}
    raw = legacy.get("new_operations_required") if isinstance(legacy, dict) else None
    if isinstance(raw, list):
        return tuple(str(x).strip() for x in raw if str(x).strip())
    return ()


def is_diagnostic_task(task: dict) -> bool:
    profile = task.get("capability_profile") or {}
    return bool(
        task.get("source") == "diagnostic_task_proposal"
        or str(profile.get("schema_version") or "").startswith("diagnostic_capability_profile.")
        or isinstance((task.get("evaluator") or {}).get("requirements"), list)
    )


def source_evaluator_software_dir(software: str) -> str:
    return "vs_code" if software == "vscode" else software


def locate_source_evaluator(task: dict, software: str, root: Path) -> Path | None:
    source = task.get("original_task") or {}
    source_id = str(source.get("id") or (task.get("capability_profile") or {}).get("source_task_id") or "")
    if not source_id:
        return None
    candidate = root / source_evaluator_software_dir(software) / f"{source_id}.json"
    return candidate.resolve() if candidate.is_file() else None


def load_task_json(path: Path, expected_round: str) -> dict:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"{path}: expected one JSON object")
    task_id = str(data.get("id") or "").strip()
    instruction = str(data.get("instruction") or "").strip()
    if not task_id or not instruction:
        raise ValueError(f"{path}: id and instruction are required")
    actual_round = task_round(data, task_id)
    if actual_round != expected_round:
        raise ValueError(f"{path}: round {actual_round!r} does not match {expected_round!r}")
    sw = task_software(data)
    if not sw:
        raise ValueError(f"{path}: cannot resolve software")
    return data


def discover_task_paths(args: argparse.Namespace) -> list[Path]:
    if args.task_json:
        paths = [abs_path(p) for p in args.task_json]
    else:
        root = abs_path(args.task_root)
        paths = sorted(root.glob(f"*-{args.round}/evolved_task.json"))
    missing = [str(p) for p in paths if not p.is_file()]
    if missing:
        raise FileNotFoundError("missing task JSON: " + ", ".join(missing))
    if not paths:
        raise FileNotFoundError(
            f"no *-{args.round}/evolved_task.json found under {abs_path(args.task_root)}"
        )
    return paths


def extract_task_id(verifier: Path) -> str:
    try:
        match = _TASK_ID_RE.search(verifier.read_text(encoding="utf-8"))
    except OSError:
        return ""
    return match.group(1) if match else ""


def read_task_entry(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}
    if isinstance(data, list):
        data = data[0] if data else {}
    return data if isinstance(data, dict) else {}


def normalized_text(value: str) -> str:
    return " ".join(str(value or "").casefold().split())


_SOURCE_MATCH_STOPWORDS = {
    "a", "an", "and", "as", "at", "by", "current", "each", "every", "for",
    "from", "i", "in", "into", "it", "its", "name", "named", "new", "of",
    "on", "right", "that", "the", "this", "to", "using", "with", "you", "your",
}


def content_tokens(value: str) -> set[str]:
    return {
        token
        for token in re.findall(r"[a-z0-9]+", str(value or "").casefold())
        if token not in _SOURCE_MATCH_STOPWORDS
    }


def task_entry_source_score(entry: dict, source_id: str, source_instruction: str) -> float:
    identifiers = {
        str(entry.get(k) or "")
        for k in ("orig_task_id", "setup_handle", "source_task_id", "id")
    }
    if source_id not in identifiers:
        return -1.0
    wanted = normalized_text(source_instruction)
    actual = normalized_text(entry.get("instruction") or "")
    if wanted and actual == wanted:
        return 10.0
    wanted_tokens = content_tokens(wanted)
    actual_tokens = content_tokens(actual)
    coverage = (
        len(wanted_tokens & actual_tokens) / len(wanted_tokens)
        if wanted_tokens else 0.0
    )
    # Lineage ids such as setup_handle identify a source workbook, not a unique
    # task. Require substantial instruction overlap before borrowing its verifier.
    # A false-negative becomes an explicit missing-source error; a false-positive
    # would evolve the wrong task semantics and is therefore more dangerous.
    if coverage < 0.5:
        return -1.0
    similarity = SequenceMatcher(None, wanted, actual).ratio() if wanted and actual else 0.0
    return 1.0 + coverage + similarity


def find_exact_task_id(root: Path, software: str, task_id: str) -> list[Path]:
    sw_root = root / software
    if not sw_root.is_dir():
        return []
    return [
        p for p in sw_root.glob(f"**/{VERIFIER_FILENAME}") if extract_task_id(p) == task_id
    ]


def source_task_id_candidates(source_id: str) -> tuple[str, ...]:
    """Return safe verifier-ID candidates for a diagnostic lineage ID.

    Multi-agent e2 tasks namespace their e1 lineage as ``<agent>-<uuid>-e1``,
    while the corresponding runs_r1 verifier retains ``<uuid>-e1`` as TASK_ID.
    Only strip a prefix when the remainder is a full UUID plus evolution round;
    arbitrary hyphenated task IDs are never rewritten.
    """
    candidates = [source_id]
    match = _AGENT_PREFIXED_UUID_ROUND_RE.fullmatch(source_id)
    if match:
        candidates.append(match.group(1))
    return tuple(candidates)


def locate_source_verifier(
    task: dict,
    software: str,
    round_name: str,
    synthesis_root: Path,
    diagnostic_runs_root: Path | None = None,
    diagnostic: bool = False,
) -> tuple[Path | None, str]:
    source = task.get("original_task") or {}
    source_id = str(source.get("id") or (task.get("capability_profile") or {}).get("source_task_id") or "")
    source_instruction = str(source.get("instruction") or "")
    if not source_id:
        return None, "no source_task_id"

    round_num = int(round_name[1:])
    if diagnostic:
        diagnostic_root = diagnostic_runs_root or (synthesis_root.parent / "synthesis_diagnose")
        if round_num == 1:
            expected = (
                diagnostic_root
                / "runs_r0"
                / software
                / source_id
                / VERIFIER_FILENAME
            )
            if expected.is_file():
                actual_task_id = extract_task_id(expected)
                # Early bootstrap verifiers predate the mandatory TASK_ID
                # declaration.  The canonical software/UUID path is already a
                # deterministic identity boundary, so accept a missing
                # declaration there while continuing to reject an explicit
                # conflicting identity.
                if actual_task_id and actual_task_id != source_id:
                    return (
                        None,
                        "diagnostic round-0 verifier TASK_ID mismatch: "
                        f"expected {source_id!r}, got {actual_task_id!r} at {expected}",
                    )
                reason = "diagnostic runs_r0 source UUID path"
                if not actual_task_id:
                    reason += " (legacy verifier without TASK_ID)"
                return expected.resolve(), reason

            # Allow a relocated task directory under the same software only when
            # its verifier declares the exact source UUID. The canonical bootstrap
            # layout above remains the first and deterministic lookup.
            exact = find_exact_task_id(diagnostic_root / "runs_r0", software, source_id)
            exact = sorted(set(p.resolve() for p in exact))
            if len(exact) == 1:
                return exact[0], "diagnostic runs_r0 exact TASK_ID fallback"
            if len(exact) > 1:
                return None, f"ambiguous diagnostic runs_r0 verifiers: {len(exact)}"
            return None, f"diagnostic runs_r0 source verifier not found: {expected}"

        previous_root = diagnostic_root / f"runs_r{round_num - 1}"
        source_candidates = source_task_id_candidates(source_id)
        exact: list[Path] = []
        for candidate in source_candidates:
            exact.extend(find_exact_task_id(previous_root, software, candidate))
        exact = sorted(set(p.resolve() for p in exact))
        if len(exact) == 1:
            reason = "previous diagnostic round exact TASK_ID match"
            if len(source_candidates) > 1 and extract_task_id(exact[0]) == source_candidates[1]:
                reason += " (agent prefix normalized)"
            return exact[0], reason
        if len(exact) > 1:
            return None, f"ambiguous previous diagnostic verifiers: {len(exact)}"
        return None, "previous diagnostic round state-hook verifier not found"

    roots: list[Path] = []
    if round_num > 1:
        roots.append(synthesis_root / f"runs_r{round_num - 1}")
    roots.append(synthesis_root / "runs")

    exact: list[Path] = []
    for root in roots:
        exact.extend(find_exact_task_id(root, software, source_id))
    exact = sorted(set(p.resolve() for p in exact))
    if len(exact) == 1:
        return exact[0], "exact TASK_ID match"
    if len(exact) > 1:
        return None, f"ambiguous exact TASK_ID matches: {len(exact)}"

    # Diagnostic source ids are often stored as lineage metadata in a synthesized
    # task_entry.json rather than as the state-hook verifier's TASK_ID.
    scored: list[tuple[float, Path]] = []
    legacy_root = synthesis_root / "runs" / software
    if legacy_root.is_dir():
        for entry_path in legacy_root.glob("*/task_entry.json"):
            verifier = entry_path.parent / VERIFIER_FILENAME
            if not verifier.is_file():
                continue
            score = task_entry_source_score(
                read_task_entry(entry_path), source_id, source_instruction
            )
            if score >= 0:
                scored.append((score, verifier.resolve()))
    if not scored:
        return None, "no state-hook source verifier"
    scored.sort(key=lambda item: (-item[0], str(item[1])))
    best_score = scored[0][0]
    best = [path for score, path in scored if score == best_score]
    if len(best) == 1:
        return best[0], f"task_entry lineage match score={best_score:.3f}"
    return None, f"ambiguous task_entry lineage matches: {len(best)} at score={best_score:.3f}"


def find_existing_output(out_root: Path, software: str, task_id: str) -> Path | None:
    sw_root = out_root / software
    if not sw_root.is_dir():
        return None
    result_matches = []
    for p in sw_root.glob(f"**/{RESULT_FILENAME}"):
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            continue
        if data.get("task_id") == task_id:
            result_matches.append(p.parent)
    if len(result_matches) == 1:
        return result_matches[0]
    verifier_matches = [p.parent for p in sw_root.glob(f"**/{VERIFIER_FILENAME}") if extract_task_id(p) == task_id]
    return verifier_matches[0] if len(verifier_matches) == 1 else None


def build_task_specs(args: argparse.Namespace) -> list[TaskSpec]:
    synthesis_root = abs_path(args.source_runs_root)
    diagnostic_runs_root = abs_path(args.diagnostic_runs_root)
    source_evaluators_root = abs_path(args.source_evaluators_root)
    round_num = int(args.round[1:])
    specs: list[TaskSpec] = []
    for path in discover_task_paths(args):
        task = load_task_json(path, args.round)
        task_id = str(task["id"])
        software = task_software(task)
        diagnostic = is_diagnostic_task(task)
        out_root = (
            abs_path(args.out_root)
            if args.out_root
            else (diagnostic_runs_root if diagnostic else synthesis_root) / f"runs_r{round_num}"
        )
        if args.software and software != normalize_software(args.software):
            continue
        if args.task_id and task_id not in set(args.task_id):
            continue
        source = task.get("original_task") or {}
        source_id = str(source.get("id") or (task.get("capability_profile") or {}).get("source_task_id") or "")
        source_verifier, lookup = locate_source_verifier(
            task,
            software,
            args.round,
            synthesis_root,
            diagnostic_runs_root=diagnostic_runs_root,
            diagnostic=diagnostic,
        )
        if source_verifier is not None:
            try:
                source_verifier.read_text(encoding="utf-8")
            except (OSError, UnicodeError) as exc:
                lookup = f"source verifier is not readable UTF-8 Python: {source_verifier}: {exc}"
                source_verifier = None
        source_evaluator = (
            locate_source_evaluator(task, software, source_evaluators_root)
            if diagnostic and round_num == 1
            else None
        )
        existing = find_existing_output(out_root, software, task_id)
        output_dir = existing or (out_root / software / task_id)
        specs.append(
            TaskSpec(
                task_json=str(path.resolve()),
                task_id=task_id,
                source_task_id=source_id,
                source_instruction=str(source.get("instruction") or ""),
                instruction=str(task["instruction"]),
                software=software,
                round=args.round,
                requirements=authoritative_requirements(task),
                source_verifier_path=str(source_verifier) if source_verifier else None,
                source_evaluator_path=str(source_evaluator) if source_evaluator else None,
                source_lookup=lookup,
                output_dir=str(output_dir.resolve()),
            )
        )
    specs.sort(key=lambda spec: (spec.software, spec.task_id))
    return specs


def checkpoint_contract(verifier: Path, expected_task_id: str) -> tuple[bool, list[str], str]:
    try:
        source = verifier.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=str(verifier))
        compile(source, str(verifier), "exec")
    except Exception as exc:
        return False, [], f"syntax: {exc}"

    task_id = ""
    terminal_evaluator = ""
    checkpoints: list[str] = []
    functions = {node.name for node in tree.body if isinstance(node, ast.FunctionDef)}
    for node in tree.body:
        if not isinstance(node, ast.Assign) or len(node.targets) != 1:
            continue
        target = node.targets[0]
        if not isinstance(target, ast.Name):
            continue
        if target.id == "TASK_ID" and isinstance(node.value, ast.Constant):
            task_id = str(node.value.value)
        if target.id == "TERMINAL_EVALUATOR" and isinstance(node.value, ast.Constant):
            terminal_evaluator = str(node.value.value)
        if target.id == "CHECKPOINTS" and isinstance(node.value, (ast.List, ast.Tuple)):
            for item in node.value.elts:
                if not isinstance(item, ast.Tuple) or len(item.elts) != 2:
                    return False, [], "CHECKPOINTS entries must be (name, function) tuples"
                name_node, fn_node = item.elts
                if not isinstance(name_node, ast.Constant) or not isinstance(name_node.value, str):
                    return False, [], "checkpoint name must be a string literal"
                if not isinstance(fn_node, ast.Name) or fn_node.id not in functions:
                    return False, [], f"checkpoint function missing for {name_node.value}"
                checkpoints.append(name_node.value)
    if task_id != expected_task_id:
        return False, checkpoints, f"TASK_ID expected {expected_task_id!r}, got {task_id!r}"
    if terminal_evaluator != "state_hook":
        return (
            False,
            checkpoints,
            "TERMINAL_EVALUATOR must be 'state_hook' for an evolved task; "
            f"got {terminal_evaluator!r}",
        )
    if not checkpoints:
        return False, [], "CHECKPOINTS is empty or missing"
    if len(checkpoints) != len(set(checkpoints)):
        return False, checkpoints, "duplicate checkpoint names"
    return True, checkpoints, "ok"


_REPORT_COVERAGE_STATUSES = {"covered", "partially_observable", "unverifiable"}


def report_requirement_coverage(
    report_path: Path, expected_total: int
) -> tuple[str, int, int, list[str]]:
    """Recover coverage metadata from the skill's required Markdown table.

    This is deliberately strict: a partially written report is not enough to
    manufacture a READY result.  Recovery is allowed only when the report has a
    complete, numbered requirement table whose terminal status is one of the
    values required by the verifier-evolver skill.
    """
    if not report_path.is_file():
        raise ValueError(f"{REPORT_FILENAME} missing")
    report = report_path.read_text(encoding="utf-8")
    rows: list[tuple[int, str, str]] = []
    in_table = False
    for line in report.splitlines():
        stripped = line.strip()
        if not in_table:
            cells = [cell.strip().casefold() for cell in stripped.strip("|").split("|")]
            if len(cells) >= 2 and cells[0] == "#" and cells[1] == "requirement":
                in_table = True
            continue
        if not stripped.startswith("|"):
            if rows:
                break
            continue
        cells = [cell.strip() for cell in stripped.strip("|").split("|")]
        if not cells or re.fullmatch(r":?-{3,}:?", cells[0]):
            continue
        if not cells[0].isdigit():
            if rows:
                break
            continue
        status = cells[-1].strip("` ").casefold().replace("-", "_").replace(" ", "_")
        if status not in _REPORT_COVERAGE_STATUSES:
            raise ValueError(
                f"requirement {cells[0]} has unsupported report status {cells[-1]!r}"
            )
        rows.append((int(cells[0]), cells[1], status))

    if not rows:
        raise ValueError("complete requirement coverage table not found in evolution_report.md")
    numbers = [number for number, _, _ in rows]
    if numbers != list(range(1, len(rows) + 1)):
        raise ValueError(f"requirement table numbering is not contiguous: {numbers}")
    if expected_total and len(rows) != expected_total:
        raise ValueError(
            f"requirement table has {len(rows)} rows, expected {expected_total}"
        )

    covered = sum(status != "unverifiable" for _, _, status in rows)
    gaps = [
        f"Requirement {number} ({status.replace('_', ' ')}): {requirement}"
        for number, requirement, status in rows
        if status != "covered"
    ]
    coverage_mode = "full" if not gaps else "partial"
    return coverage_mode, len(rows), covered, gaps


def recover_missing_ready_result(spec: TaskSpec, checkpoint_names: list[str]) -> dict[str, Any]:
    """Mechanically finalize an interrupted, independently validated output.

    Codex can be interrupted after writing the report and verifier but before
    writing ``evolution_result.json``.  The batch runner has already repeated
    the syntax, contract, and static gates before calling this helper.  Recover
    only metadata stated in the required report table; never infer full
    coverage from the presence of Python code alone.
    """
    out_dir = Path(spec.output_dir)
    coverage_mode, requirements_total, requirements_covered, gaps = (
        report_requirement_coverage(out_dir / REPORT_FILENAME, len(spec.requirements))
    )
    result = {
        "schema_version": "verifier_evolution_result.v1",
        "task_id": spec.task_id,
        "software": spec.software,
        "round": spec.round,
        "mode": "evolve",
        "status": "ready",
        "coverage_mode": coverage_mode,
        "source_verifier_path": spec.source_verifier_path,
        "source_evaluator_path": spec.source_evaluator_path,
        "verifier_path": str((out_dir / VERIFIER_FILENAME).resolve()),
        "checkpoint_names": checkpoint_names,
        "requirements_total": requirements_total,
        "requirements_covered": requirements_covered,
        "unverifiable_requirements": gaps,
        "validation": {"syntax": True, "contract": True, "static": True},
        "error_code": None,
        "error": None,
        "recovered_by_batch_runner": True,
    }
    save_json_atomic(out_dir / RESULT_FILENAME, result)
    return result


def inspect_output(spec: TaskSpec, require_static: bool = True) -> dict:
    out_dir = Path(spec.output_dir)
    result_path = out_dir / RESULT_FILENAME
    verifier = out_dir / VERIFIER_FILENAME
    result: dict[str, Any] = {}
    result_missing = not result_path.is_file()
    if not result_missing:
        try:
            result = json.loads(result_path.read_text(encoding="utf-8"))
        except Exception as exc:
            return {"terminal": False, "ready": False, "status": "invalid", "error": f"result JSON: {exc}"}
        if result.get("task_id") != spec.task_id:
            return {"terminal": False, "ready": False, "status": "invalid", "error": "result task_id mismatch"}
        status = result.get("status")
        if status == "blocked_unverifiable":
            return {"terminal": True, "ready": False, "status": status, "result": result}
        if status == "error":
            if (
                result.get("error_code") == "missing_source_verifier"
                and spec.source_verifier_path is None
            ):
                return {
                    "terminal": True,
                    "ready": False,
                    "status": status,
                    "error": result.get("error"),
                    "result": result,
                }
            return {"terminal": False, "ready": False, "status": status, "result": result}
    if not verifier.is_file():
        return {"terminal": False, "ready": False, "status": "missing", "error": "01_verifier.py missing"}
    ok, names, message = checkpoint_contract(verifier, spec.task_id)
    if not ok:
        return {"terminal": False, "ready": False, "status": "invalid", "error": message, "checkpoints": names}
    if require_static:
        try:
            from state_hooks.synthesis.validators import channel_a_static

            static = channel_a_static(verifier)
            if not static.ok:
                return {
                    "terminal": False,
                    "ready": False,
                    "status": "invalid",
                    "error": f"static validation failed: {static.issues}",
                    "checkpoints": names,
                }
        except Exception as exc:
            return {"terminal": False, "ready": False, "status": "invalid", "error": f"static validation error: {exc}", "checkpoints": names}
    if result_missing:
        if not require_static:
            return {
                "terminal": False,
                "ready": False,
                "status": "missing_result",
                "error": f"{RESULT_FILENAME} missing; static validation is required for recovery",
                "checkpoints": names,
            }
        try:
            result = recover_missing_ready_result(spec, names)
        except Exception as exc:
            return {
                "terminal": False,
                "ready": False,
                "status": "missing_result",
                "error": f"{RESULT_FILENAME} missing and safe recovery failed: {exc}",
                "checkpoints": names,
            }
        return {
            "terminal": True,
            "ready": True,
            "status": "ready",
            "checkpoints": names,
            "result": result,
            "recovered_result": True,
        }
    return {"terminal": True, "ready": True, "status": "ready", "checkpoints": names, "result": result}


def build_prompt(spec: TaskSpec, traj_dir: str | None) -> str:
    source = spec.source_verifier_path or "NONE"
    source_evaluator = spec.source_evaluator_path or "NONE"
    traj = str(abs_path(traj_dir)) if traj_dir and not re.match(r"^[^/]+:/", traj_dir) else (traj_dir or "NONE")
    requirement_note = (
        f"The task has {len(spec.requirements)} authoritative evaluator.requirements; cover all of them."
        if spec.requirements
        else "No evaluator.requirements list is present; decompose every instruction clause mechanically."
    )
    return "\n".join(
        [
            "Use $verifier-evolver for exactly ONE task.",
            "STEP 0 (mandatory): read the complete skill before taking any task action:",
            "  cat .agents/skills/verifier-evolver/SKILL.md",
            "",
            "Inputs:",
            f"  task_json = {spec.task_json}",
            f"  output_dir = {spec.output_dir}",
            f"  source_verifier_path = {source}",
            f"  source_evaluator_path = {source_evaluator}",
            f"  traj_dir = {traj}",
            f"  software = {spec.software}",
            f"  round = {spec.round}",
            "",
            f"Source lookup: {spec.source_lookup}",
            requirement_note,
            "Evolution-only contract: source_verifier_path must be an existing readable file.",
            "If it is NONE or unreadable, write status=error with error_code=missing_source_verifier and stop.",
            "Never generate a verifier from scratch and never substitute source_evaluator_path for Python source.",
            "Treat task.evaluator.requirements as authoritative when present.",
            "Maximize observable coverage: an unobservable requirement is a documented gap, not by itself a block. If at least one meaningful target checkpoint can be implemented, write a validated verifier with status=ready and coverage_mode=partial; block only when zero meaningful checkpoints are possible.",
            "Set TERMINAL_EVALUATOR = 'state_hook' in the evolved verifier. The source task's native_osworld evaluator, if any, only scores the original task and must not be inherited.",
            "Do not scan or process any other task. Do not update round summaries.",
            "Do not edit the task JSON, adapters, catalogs, skills, or files outside output_dir.",
            "Use Python for JSON inspection; do not assume jq is installed.",
            f"Write {REPORT_FILENAME} and {RESULT_FILENAME}; write {VERIFIER_FILENAME} only when status=ready.",
            "Run every validation gate in the skill before reporting ready.",
        ]
    )


def load_status(path: Path) -> dict:
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


def save_json_atomic(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


def write_missing_source_result(spec: TaskSpec) -> dict[str, Any]:
    """Write a deterministic evolution error without spending a Codex call."""
    out_dir = Path(spec.output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    message = (
        "Evolution requires an existing readable source verifier; none was resolved. "
        f"Source lookup: {spec.source_lookup}. Bootstrap or restore the source verifier, "
        "then rerun this task. No from-scratch verifier was generated."
    )
    result = {
        "schema_version": "verifier_evolution_result.v1",
        "task_id": spec.task_id,
        "software": spec.software,
        "round": spec.round,
        "mode": "evolve",
        "status": "error",
        "coverage_mode": "none",
        "source_verifier_path": None,
        "source_evaluator_path": spec.source_evaluator_path,
        "verifier_path": None,
        "checkpoint_names": [],
        "requirements_total": len(spec.requirements),
        "requirements_covered": 0,
        "unverifiable_requirements": [],
        "validation": {"syntax": False, "contract": False, "static": False},
        "error_code": "missing_source_verifier",
        "error": message,
    }
    save_json_atomic(out_dir / RESULT_FILENAME, result)
    (out_dir / REPORT_FILENAME).write_text(
        "\n".join(
            [
                f"# Verifier Evolution: {spec.task_id}",
                "",
                "## Result",
                "",
                "- Status: `error`",
                "- Mode: `evolve`",
                "- Error code: `missing_source_verifier`",
                f"- Software: `{spec.software}`",
                f"- Round: `{spec.round}`",
                "",
                "## Source lookup",
                "",
                spec.source_lookup,
                "",
                "## Required repair",
                "",
                "Bootstrap or restore the exact ancestor `01_verifier.py`, then rerun. ",
                "The evolution-only pipeline did not generate a replacement from scratch.",
                "",
            ]
        ),
        encoding="utf-8",
    )
    return result


def should_skip(spec: TaskSpec, args: argparse.Namespace, status: dict) -> bool:
    if args.force:
        return False
    inspected = inspect_output(spec)
    if inspected["terminal"]:
        return True
    if args.retry_failed:
        previous = (status.get(spec.task_id) or {}).get("status")
        return previous not in ("failed", "error", "timeout", "invalid")
    return False


def run_one(spec: TaskSpec, args: argparse.Namespace, status_path: Path) -> dict:
    global _start_counter
    if spec.source_verifier_path is None:
        started = time.time()
        result = write_missing_source_result(spec)
        record = {
            "task_id": spec.task_id,
            "software": spec.software,
            "round": spec.round,
            "status": "error",
            "ready": False,
            "output_dir": spec.output_dir,
            "source_verifier_path": None,
            "source_evaluator_path": spec.source_evaluator_path,
            "source_lookup": spec.source_lookup,
            "exit_code": None,
            "timed_out": False,
            "duration_seconds": int(time.time() - started),
            "error": result["error"],
            "error_code": result["error_code"],
            "checkpoints": [],
            "usage": {},
            "steps": {},
            "finished_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        }
        with _status_lock:
            status = load_status(status_path)
            status[spec.task_id] = record
            save_json_atomic(status_path, status)
        print(
            f"  ERROR missing_source  {spec.software}/{spec.task_id} "
            "(Codex not launched)",
            flush=True,
        )
        return record

    with _start_lock:
        delay = _start_counter * args.stagger
        _start_counter += 1
    if delay:
        time.sleep(delay)

    out_dir = Path(spec.output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    prompt = build_prompt(spec, args.traj_dir)
    started = time.time()
    final_state = None
    last_error = ""
    timed_out = False
    rc = -1

    for attempt in range(args.api_retries + 1):
        if attempt:
            wait = args.retry_backoff * attempt
            print(f"  RETRY {spec.task_id} attempt={attempt + 1} wait={wait:.0f}s", flush=True)
            if wait:
                time.sleep(wait)
        log = out_dir / ("codex_evolve.jsonl" if attempt == 0 else f"codex_evolve.attempt{attempt}.jsonl")
        last_msg = out_dir / ("last_message.txt" if attempt == 0 else f"last_message.attempt{attempt}.txt")
        try:
            rc, timed_out, final_state, last_error = codex_runtime.run_codex_job(
                spec.task_id, prompt, log, last_msg, args, args.timeout
            )
        except Exception as exc:
            rc, timed_out, final_state, last_error = -1, False, None, str(exc)
        inspected = inspect_output(spec)
        if inspected["terminal"]:
            break
        if timed_out:
            break
        if rc == 0 and not (final_state and final_state.is_error):
            last_error = inspected.get("error") or last_error

    inspected = inspect_output(spec)
    if inspected["terminal"]:
        result_status = inspected["status"]
    elif timed_out:
        result_status = "timeout"
    elif rc == 0:
        result_status = "invalid"
    else:
        result_status = "failed"
    elapsed = int(time.time() - started)
    record = {
        "task_id": spec.task_id,
        "software": spec.software,
        "round": spec.round,
        "status": result_status,
        "ready": bool(inspected.get("ready")),
        "output_dir": spec.output_dir,
        "source_verifier_path": spec.source_verifier_path,
        "source_evaluator_path": spec.source_evaluator_path,
        "source_lookup": spec.source_lookup,
        "exit_code": rc,
        "timed_out": timed_out,
        "duration_seconds": elapsed,
        "error": inspected.get("error") or last_error or None,
        "checkpoints": inspected.get("checkpoints") or [],
        "usage": final_state.usage_summary() if final_state else {},
        "steps": final_state.step_summary() if final_state else {},
        "finished_at": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    with _status_lock:
        status = load_status(status_path)
        status[spec.task_id] = record
        save_json_atomic(status_path, status)
    icon = "READY" if record["ready"] else result_status.upper()
    print(f"  {icon:20s} {spec.software}/{spec.task_id} ({elapsed}s)", flush=True)
    return record


def print_task_table(specs: list[TaskSpec], args: argparse.Namespace) -> None:
    print(f"Tasks: {len(specs)}  round={args.round}  concurrency={args.concurrency}")
    print(f"Backend: {codex_runtime.backend_label(args)}  model={args.model}")
    for index, spec in enumerate(specs, 1):
        mode = "evolve" if spec.source_verifier_path else "error:missing_source"
        print(
            f"  {index:3d}. {spec.software}/{spec.task_id}  mode={mode} "
            f"requirements={len(spec.requirements)}  source={spec.source_lookup}"
        )


def resolve_batch_out_root(specs: list[TaskSpec], args: argparse.Namespace) -> Path:
    if args.out_root:
        return abs_path(args.out_root)
    roots = {Path(spec.output_dir).parents[1] for spec in specs}
    if len(roots) == 1:
        return next(iter(roots))
    if len(roots) > 1:
        raise ValueError(
            "one batch cannot mix output roots; pass --out-root or split diagnostic and legacy tasks"
        )
    round_num = int(args.round[1:])
    task_root_name = abs_path(args.task_root).name
    base = (
        abs_path(args.diagnostic_runs_root)
        if task_root_name == "evolve_diagnose"
        else abs_path(args.source_runs_root)
    )
    return base / f"runs_r{round_num}"


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    specs = build_task_specs(args)
    out_root = resolve_batch_out_root(specs, args)
    status_path = out_root / STATUS_FILENAME
    status = load_status(status_path)

    before = len(specs)
    specs = [spec for spec in specs if not should_skip(spec, args, status)]
    skipped = before - len(specs)
    if args.n is not None:
        specs = specs[: args.n]
    print_task_table(specs, args)
    print(f"Skipped terminal outputs: {skipped}")
    print(f"Output root: {out_root}")
    if not specs:
        print("Nothing to do.")
        return 0
    if args.dry_run:
        print("Dry run: no Codex processes launched.")
        return 0

    if any(spec.source_verifier_path for spec in specs):
        preflight = codex_runtime.preflight_backend(args)
        print(f"Backend preflight: {preflight}")
    else:
        print("Backend preflight: skipped (all pending tasks are missing source verifiers)")
    results: list[dict] = []
    with ThreadPoolExecutor(max_workers=args.concurrency) as pool:
        futures = {pool.submit(run_one, spec, args, status_path): spec for spec in specs}
        for future in as_completed(futures):
            spec = futures[future]
            try:
                results.append(future.result())
            except Exception as exc:
                results.append(
                    {
                        "task_id": spec.task_id,
                        "software": spec.software,
                        "round": spec.round,
                        "status": "error",
                        "ready": False,
                        "output_dir": spec.output_dir,
                        "error": str(exc),
                        "usage": {},
                    }
                )

    counts: dict[str, int] = {}
    for result in results:
        counts[result["status"]] = counts.get(result["status"], 0) + 1
    summary = {
        "schema_version": "verifier_evolver_batch_summary.v1",
        "round": args.round,
        "task_root": str(abs_path(args.task_root)),
        "out_root": str(out_root),
        "backend": args.backend,
        "model": args.model,
        "total": len(results),
        "skipped": skipped,
        "counts": counts,
        "ready": sum(1 for result in results if result.get("ready")),
        "usage": {
            key: sum(int((result.get("usage") or {}).get(key) or 0) for result in results)
            for key in (
                "input_tokens",
                "cached_input_tokens",
                "output_tokens",
                "reasoning_output_tokens",
                "total_tokens",
            )
        },
        "results": sorted(results, key=lambda item: (item["software"], item["task_id"])),
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    save_json_atomic(out_root / SUMMARY_FILENAME, summary)
    print("\nVerifier evolution batch complete")
    print(f"  Ready:   {summary['ready']}/{summary['total']}")
    print(f"  Counts:  {counts}")
    print(f"  Tokens:  {summary['usage']['total_tokens']}")
    print(f"  Summary: {out_root / SUMMARY_FILENAME}")
    hard_failures = {"failed", "error", "timeout", "invalid"}
    return 1 if any(result["status"] in hard_failures for result in results) else 0


if __name__ == "__main__":
    raise SystemExit(main())
