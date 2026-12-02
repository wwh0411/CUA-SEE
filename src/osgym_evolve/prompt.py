from __future__ import annotations

from pathlib import Path


def build_evolution_prompt(
    *,
    job_path: Path,
    manifest_path: Path,
    output_dir: Path,
    skill_path: Path,
    schema_path: Path,
    registry_path: Path,
    source_task_path: Path | None,
    strict_semantics: bool,
) -> str:
    source_line = str(source_task_path) if source_task_path else "unavailable"
    validation_command = f"osgym-evolve validate {output_dir}"
    if source_task_path:
        validation_command += f" --source-task {source_task_path}"
    elif not strict_semantics:
        validation_command += " --no-strict-semantics"
    return f"""Use the benchmark-evolver instructions for exactly one OSWorld task.

Read completely before acting:
- {skill_path}
- {schema_path}

Authoritative inputs:
- cohort manifest: {manifest_path}
- cohort task job: {job_path}
- source task: {source_line}
- coverage registry: {registry_path}
- output directory: {output_dir}

Read every replicate listed in the job. Preserve invalid/confounded observations
instead of silently dropping them. Evidence integrity is separate from agent
success; a valid zero score is clean and max-step termination can be clean
censored evidence.

Generate four candidates when feasible: difficulty, coverage,
transfer_and_escalation, and combined. Select only a natural, feasible,
uniquely-verifiable candidate that preserves the lineage anchor and grows
difficulty or exact coverage without material difficulty regression.

For coverage growth, atomically claim the exact cell before finalizing:
  osgym-evolve coverage claim --registry {registry_path} \
    --task-id <source-task-id> --evol-id <evol-id> \
    --surface <feature|capability> <cell arguments>
Copy the returned claim into benchmark_gate.coverage_registry_claim. Do not edit
the registry JSON directly. Difficulty-only tasks must not retain a claim.

The semantic non-regression gate is independent of self-declared growth fields.
Copy the source task's structured measurable_obligations and add/increase only
measurable demands. Every evolved obligation needs an evaluator requirement
with the same verifier_key. Do not use filename/value-only restatement, easier
operation substitution, or horizontal transfer as growth.

Write only inside {output_dir}. A successful task requires exactly:
- evolved_task.json
- capability_profile.json
- cohort_analysis.json
- analysis.md
- task_card.json

Use benchmark_capability_profile.v2 with exactly the seven canonical dimensions
and the literal typed factor contract. Keep evaluator.status set to
proposal_pending_verifier. Copy the same growth mode and benchmark gate across
artifacts. If evidence or feasibility prevents a valid evolution, write only a
current-policy rejected_task.json with evidence-backed reasons.

Before finishing, run:
  {validation_command}
Resolve every error without changing task intent. Do not modify this package,
the source task, the cohort job, or the coverage registry directly.
"""


def build_correction_prompt(
    *, output_dir: Path, source_task_path: Path | None, errors: list[str]
) -> str:
    source_line = str(source_task_path) if source_task_path else "unavailable"
    formatted = "\n".join(f"- {error}" for error in errors)
    return f"""Correct schema and cross-artifact consistency for the existing
benchmark evolution output at {output_dir}. This is not a redesign pass.

Source task: {source_line}
Errors:
{formatted}

Edit only files inside the output directory. Preserve instruction, lineage,
candidate intent, obligations, verifier requirements, and coverage. Do not
claim or edit the registry. Then run:
  osgym-evolve validate {output_dir} --source-task {source_line}
"""
