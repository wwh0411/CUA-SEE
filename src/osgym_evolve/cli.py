from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

from . import coverage
from .io_utils import read_object
from .pipeline import plan_run, run_pipeline
from .semantic_gate import compare_semantics
from .validation import validate_output


PACKAGE_ROOT = Path(__file__).resolve().parents[2]


def _json(value: object) -> None:
    print(json.dumps(value, indent=2, ensure_ascii=False))


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Minimal OS-Gym benchmark evolver")
    sub = parser.add_subparsers(dest="command", required=True)

    run = sub.add_parser("run", help="scan, plan, or run a cohort evolution batch")
    run.add_argument("--traj-dir", required=True)
    run.add_argument("--round", default="e1")
    run.add_argument("--output-dir", default=None)
    run.add_argument("--source-task-dir")
    run.add_argument("--agent", action="append", default=[])
    run.add_argument("--traj-layout", choices=("auto", "agent-first", "round-first"), default="auto")
    run.add_argument("--minimum-observed-agents", type=int, default=1)
    run.add_argument("--minimum-clean-agents", type=int, default=1)
    run.add_argument("--max-steps", type=int, default=50)
    run.add_argument("--pass-threshold", type=float, default=0.99)
    run.add_argument("--fail-threshold", type=float, default=0.01)
    run.add_argument("--task-id", action="append", default=[])
    run.add_argument("--n", type=int)
    run.add_argument("--concurrency", type=int, default=3)
    run.add_argument("--model", default="gpt-5.5")
    run.add_argument("--codex-bin")
    run.add_argument("--timeout", type=int, default=2700)
    run.add_argument("--schema-correction-attempts", type=int, default=1)
    run.add_argument("--no-strict-semantics", action="store_true")
    run.add_argument("--dry-run", action="store_true")

    validate = sub.add_parser("validate", help="validate one evolved output directory")
    validate.add_argument("output_dir")
    validate.add_argument("--source-task")
    validate.add_argument("--no-strict-semantics", action="store_true")

    semantic = sub.add_parser("semantic", help="compare source/evolved measurable obligations")
    semantic.add_argument("source_task")
    semantic.add_argument("evolved_task")

    sub.add_parser("samples", help="run bundled task/verifier and semantic-gate samples")

    cov = sub.add_parser("coverage", help="manage the atomic round coverage registry")
    cov_sub = cov.add_subparsers(dest="coverage_command", required=True)
    init = cov_sub.add_parser("init")
    init.add_argument("--registry", required=True)
    init.add_argument("--round", required=True)
    init.add_argument("--parent")
    show = cov_sub.add_parser("show")
    show.add_argument("--registry", required=True)
    claim = cov_sub.add_parser("claim")
    claim.add_argument("--registry", required=True)
    claim.add_argument("--task-id", required=True)
    claim.add_argument("--evol-id", required=True)
    claim.add_argument("--surface", choices=("feature", "capability"), required=True)
    claim.add_argument("--software")
    claim.add_argument("--category")
    claim.add_argument("--operation")
    claim.add_argument("--dimension")
    claim.add_argument("--intensity", type=int)
    claim.add_argument("--ttl", type=int, default=7200)
    commit = cov_sub.add_parser("commit")
    commit.add_argument("--registry", required=True)
    commit.add_argument("--claim-id", required=True)
    commit.add_argument("--artifact-dir")
    release = cov_sub.add_parser("release")
    release.add_argument("--registry", required=True)
    release.add_argument("--claim-id", required=True)
    release.add_argument("--reason", default="manual_release")
    return parser


def _run(args: argparse.Namespace) -> int:
    output = args.output_dir or str(PACKAGE_ROOT / "outputs" / args.round)
    manifest, jobs = plan_run(
        traj_dir=args.traj_dir,
        target_round=args.round,
        output_dir=output,
        source_task_dir=args.source_task_dir,
        agents=args.agent or None,
        layout=args.traj_layout,
        minimum_observed_agents=args.minimum_observed_agents,
        minimum_clean_agents=args.minimum_clean_agents,
        max_steps=args.max_steps,
        pass_threshold=args.pass_threshold,
        fail_threshold=args.fail_threshold,
        task_ids=set(args.task_id) if args.task_id else None,
    )
    selected = jobs[: args.n] if args.n else jobs
    if args.dry_run:
        _json(
            {
                "dry_run": True,
                "manifest": manifest,
                "jobs": [
                    {
                        "source_task_id": job["source_task_id"],
                        "evol_id": job["evol_id"],
                        "observed_agents": job["observed_agents"],
                        "clean_agents": job["clean_agents"],
                        "episode_count": job["runner_hints"]["episode_count"],
                        "source_task_path": job["source_task_path"],
                    }
                    for job in selected
                ],
            }
        )
        return 0
    missing_sources = [job["source_task_id"] for job in selected if not job["source_task_path"]]
    if missing_sources and not args.no_strict_semantics:
        _json(
            {
                "error": "strict semantic validation requires a source task for every selected job",
                "missing_source_tasks": missing_sources,
                "hint": "pass --source-task-dir or explicitly use --no-strict-semantics",
            }
        )
        return 2
    summary = run_pipeline(
        manifest=manifest,
        jobs=jobs,
        output_dir=output,
        model=args.model,
        codex_bin=args.codex_bin,
        timeout=args.timeout,
        concurrency=args.concurrency,
        n=args.n,
        strict_semantics=not args.no_strict_semantics,
        correction_attempts=args.schema_correction_attempts,
    )
    _json(summary)
    return 0 if not summary["failed"] else 1


def _coverage(args: argparse.Namespace) -> int:
    command = args.coverage_command
    if command == "init":
        result = coverage.initialize(args.registry, args.round, args.parent)
    elif command == "show":
        result = coverage.read_registry(args.registry)
    elif command == "claim":
        cell = (
            {"software": args.software, "category": args.category, "operation": args.operation}
            if args.surface == "feature"
            else {"dimension": args.dimension, "intensity": args.intensity}
        )
        result = coverage.claim(
            args.registry,
            task_id=args.task_id,
            evol_id=args.evol_id,
            surface=args.surface,
            cell=cell,
            ttl=args.ttl,
        )
    elif command == "commit":
        result = coverage.commit(
            args.registry, claim_id=args.claim_id, artifact_dir=args.artifact_dir
        )
    else:
        result = coverage.release(
            args.registry, claim_id=args.claim_id, reason=args.reason
        )
    _json(result)
    return 0 if result.get("ok", True) else 1


def _samples() -> int:
    samples = PACKAGE_ROOT / "samples"
    checks: list[dict[str, object]] = []
    for directory in sorted(path for path in samples.iterdir() if path.is_dir()):
        verifier = directory / "verifier.py"
        pass_state = directory / "states" / "pass.json"
        fail_state = directory / "states" / "fail.json"
        if verifier.is_file():
            passed = subprocess.run(
                [sys.executable, str(verifier), str(pass_state)], capture_output=True, text=True
            )
            failed = subprocess.run(
                [sys.executable, str(verifier), str(fail_state)], capture_output=True, text=True
            )
            checks.append(
                {
                    "sample": directory.name,
                    "pass_fixture_accepted": passed.returncode == 0,
                    "fail_fixture_rejected": failed.returncode != 0,
                }
            )
        source = directory / "source_task.json"
        evolved = directory / "expected_evolved_task.json"
        bad = directory / "bad_evolved_task.json"
        target = evolved if evolved.is_file() else bad
        if source.is_file() and target.is_file():
            semantic = compare_semantics(read_object(source), read_object(target))
            expected = not bad.is_file()
            checks.append(
                {
                    "sample": directory.name,
                    "semantic_status": semantic.status,
                    "semantic_expected": "pass" if expected else "fail",
                    "semantic_correct": semantic.passed == expected,
                }
            )
    ok = all(
        bool(row.get("pass_fixture_accepted", True))
        and bool(row.get("fail_fixture_rejected", True))
        and bool(row.get("semantic_correct", True))
        for row in checks
    )
    _json({"passed": ok, "checks": checks})
    return 0 if ok else 1


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.command == "run":
        return _run(args)
    if args.command == "validate":
        source = read_object(args.source_task) if args.source_task else None
        result = validate_output(
            args.output_dir,
            source_task=source,
            strict_semantics=not args.no_strict_semantics,
        )
        _json(result.to_dict())
        return 0 if result.passed else 1
    if args.command == "semantic":
        result = compare_semantics(read_object(args.source_task), read_object(args.evolved_task))
        _json(result.to_dict())
        return 0 if result.passed else 1
    if args.command == "samples":
        return _samples()
    return _coverage(args)
