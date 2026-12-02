# CUA-SEE

**Self-Evolving Evaluation Environments for Computer-Use Agents**

CUA-SEE turns computer-use evaluation into a closed loop: rollout evidence guides
the next tasks, task requirements guide executable verifiers, and verified
rollouts update what the evaluation system knows about an agent.

| Component | Goal | Evidence and output |
| --- | --- | --- |
| **Benchmark evolution** | Expand evaluation **scope** | Aligned multi-agent trajectories → lineage-preserving difficulty and feature-coverage growth |
| **Diagnostic evolution** | Increase diagnostic **resolution** | Agent-specific longitudinal evidence → controlled capability-boundary probes |
| **Verifier evolution** | Improve measurement **precision** | Atomic requirements + native state → executable checkpoints and explicit coverage gaps |

```mermaid
flowchart LR
    A[Tasks + verifiers] --> B[Agent rollouts]
    B --> C[Validity-filtered evidence]
    C --> D[Benchmark evolution: scope]
    C --> E[Diagnostic evolution: resolution]
    D --> F[New task requirements]
    E --> F
    F --> G[Verifier evolution: precision]
    H[Native state / CanonicalState] --> G
    G --> A
```

## Why self-evolving evaluation?

Fixed benchmarks reach difficulty ceilings, cover a narrow slice of application
functionality, and compress diverse failures into aggregate scores. CUA-SEE
preserves task lineage while changing what is measured and how precisely it is
measured. A diagnostic probe can become easier when that isolates a failure;
a shared benchmark must justify measurable difficulty or coverage growth.

Execution validity is distinct from success. Missing results, broken setup,
unreliable verifiers, and step-budget exhaustion carry different meanings.
Partial credit and checkpoint histories are retained.

## Repository

| Path | Contents |
| --- | --- |
| `src/osgym_evolve/` | Cohort evidence, planning, atomic coverage registry, semantic checks, and Codex execution |
| `scripts/run_task_evolver_parallel_codex.py` | Diagnostic batch planning and per-dispatch task evolution |
| `scripts/run_verifier_evolver_parallel_codex.py` | Verifier discovery, evolution, validation, and resumable execution |
| `state_hooks/adapter/` | Application adapters, `CanonicalState`, and state catalogs |
| `state_hooks/synthesis/` | Static/isolation validators and live PRE/PASS execution |
| `.agents/skills/` | Diagnostic and verifier specifications, including information-isolated review |
| `resources/benchmark-evolver/` | Benchmark policy, schemas, and eight core software taxonomies |
| `samples/`, `tests/` | Synthetic examples and offline checks |
| `docs/` | Method, workflows, experimental context, and release scope |

The eight core applications are Chrome, GIMP, LibreOffice Calc, Impress, Writer,
Thunderbird, VLC, and Visual Studio Code. Additional adapters are extension
points whose availability depends on the application and its state-export API.

**Run now:** synthetic examples, evidence normalization, dry-run planning,
schema/semantic validation, and checkpoint fixture checks.
**Supply your own environment:** model-backed generation, native state capture,
round-zero verifier bootstrap, and desktop rollouts. VM images, the experiment
controller, credentials, and the full trajectory corpus are not bundled.
See [release scope](docs/release-scope.md).

## Quick start

Python 3.10+ is required. Use Linux for production desktop experiments; offline
examples also run on macOS.

```bash
git clone https://github.com/wwh0411/CUA-SEE.git
cd CUA-SEE
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[test,state]'
pytest -q
cua-see samples
python scripts/validate_state_hook.py samples/state_hook_precision
```

These checks call no model and launch no application. `osgym-evolve` remains an
alias for `cua-see`.

### Benchmark evolution

Preview a cohort plan with synthetic trajectories:

```bash
cua-see run \
  --traj-dir tests/fixtures/synthetic_cohort \
  --source-task-dir tests/fixtures/source_tasks \
  --round e1 --output-dir outputs/benchmark/e1 --dry-run
```

For generation, authenticate a working Codex CLI, supply your trajectories and
source tasks, and remove `--dry-run`. Bound the batch with `--n` and
`--concurrency`. The reader accepts `<agent>/round0/<task>/<run>/` and
`round0/<agent>/<task>/<run>/`; runs supply `traj.json`, `result.txt`, and
optionally `checkpoints.jsonl`. Compatible replicates are preserved.

The semantic gate checks structured obligations and rejects superficial
filename/value substitutions. It is a conservative check, **not a general proof
of semantic non-regression**. Missing structured obligations are inconclusive
under strict validation. Task outputs remain proposals until verifiers are built.

### Diagnostic evolution

Plan the round, then realize individual dispatch rows:

```bash
python scripts/run_task_evolver_parallel_codex.py \
  --traj-dir /path/to/agent/round0 --round e1 --agent-id target-agent \
  --output-dir outputs/diagnostic \
  --dispatch-file outputs/diagnostic/e1/dispatch.jsonl \
  --backend codex-subscription --planner-only

python scripts/run_task_evolver_parallel_codex.py \
  --traj-dir /path/to/agent/round0 --round e1 --agent-id target-agent \
  --output-dir outputs/diagnostic/e1/tasks \
  --dispatch-file outputs/diagnostic/e1/dispatch.jsonl \
  --reuse-dispatch --backend codex-subscription --n 3 --concurrency 2
```

A probe targets one primary capability at a controlled intensity. Clean passes
support upward probes; failures support downward probes; partial, censored, and
confounded observations call for controlled deconfounding or replication.
[Workflow details](docs/workflows.md) cover artifacts, backends, and later rounds.

### Verifier evolution

Supply source verifiers and inspect resolution before generation:

```bash
python scripts/run_verifier_evolver_parallel_codex.py \
  --task-root outputs/diagnostic/e1/tasks \
  --source-runs-root /path/to/source-verifiers \
  --diagnostic-runs-root /path/to/diagnostic-verifiers \
  --out-root outputs/verifiers/e1 \
  --round e1 --backend codex-subscription --n 3 --concurrency 2 --dry-run
```

Remove `--dry-run` after inspecting source resolution. Missing source verifiers
produce an explicit error; evolution does not substitute for bootstrap.
Checkpoints return a `Reason` and register in `CHECKPOINTS`. Sound partial
verifiers retain explicit coverage gaps; no observable target effect means the
task cannot be ready.

The [state-hook example](samples/state_hook_precision/README.md) checks one PASS
state and one isolated negative per checkpoint. Static readiness and behavioral
discrimination are separate gates. Real software validation also needs captured
PRE/PASS states and information-isolated adversarial review.

## Capability dimensions

| Dimension | Controlled task demand |
| --- | --- |
| Scale consistency | Apply operations consistently across objects or records |
| Precision control | Meet numerical, formatting, geometric, or timing tolerances |
| Target grounding | Identify intended objects among plausible alternatives |
| State-dependent reasoning | Choose actions from the current application state |
| Procedure following | Preserve workflow dependencies and ordering |
| Feature integration | Combine coherent application features |
| Verification and control | Check effects, detect unintended changes, and correct deviations |

Intensity is 0–5 and describes **task demand**, not a predicted agent score.
Action families are recorded separately as exposure.

## Paper and experimental context

This implementation accompanies **Self-Evolving Evaluation Environments for
Computer-Use Agents**. The reference manuscript evaluates 100 lineage-aligned
task groups over R0–R4 with five agents across eight core applications, yielding
2,500 planned task–agent observations.

It reports mean score decreasing from **0.618 at R1 to 0.484 at R4**, mean
interaction length increasing from **28.0 to 41.1 steps**, and exact feature
operations expanding **3.65× by R4**. An independent audit of 400 Kimi
trajectories reports **84.0%** binary agreement with checkpoint verifiers and
**Cohen's κ = 0.640**. These are manuscript results; synthetic examples here do
not reproduce those measurements. See [experimental context](docs/experiments.md).
A public paper link and archival citation can be added when available.

## Attribution and license

CUA-SEE was extracted from OS-Gym, which builds on
[OSWorld](https://github.com/xlang-ai/OSWorld). Retained code is distributed under
[Apache-2.0](LICENSE), with upstream attribution in [NOTICE](NOTICE).
Third-party applications and separately obtained datasets retain their own
licenses. [PRIVACY.md](PRIVACY.md) describes the source/data sharing boundary.
