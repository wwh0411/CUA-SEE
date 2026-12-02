# Experimental context

The README follows the latest complete locally available reference manuscript,
*Self-Evolving Evaluation Environments for Computer-Use Agents*. This release
does not package its manuscript source or full experimental dataset.

| Protocol | Manuscript setting |
| --- | --- |
| Benchmark | 100 lineage-aligned tasks, R0–R4, eight core applications |
| Agents | Kimi, Seed, Gemini, Qwen, GPT; 2,500 planned observations |
| Budget | 50 environment interactions per episode |
| Diagnosis | Agent-specific probes; matched R0 and E1–E3 matrices |
| Verifier audit | 400 Kimi trajectories over four evolution rounds |

Reported R1→R4 changes: mean normalized score 0.618→0.484; mean interaction
length 28.0→41.1. Exact feature operations expand 3.65× by R4. The audit reports
84.0% binary agreement and Cohen's κ = 0.640. These are manuscript results,
not offline test-suite results.

## Interpretation

Intensity and designed coverage are task properties. Agent ability requires
eligible rollout evidence. Matrix percentages are task-weighted mean checkpoint
scores, not necessarily full-task pass rates. Unavailable scores are not failures.

Valid scores ≥0.99 indicate pass, ≤0.01 indicate fail, and intermediate scores
retain partial credit. Zero-score runs exhausting the budget are censored.
Invalid setup, missing evidence, and blocking confounds are separate outcomes.
Sound partial verifiers contribute evidence with their gaps preserved.

Disagreement audits still expose incomplete state, omitted requirements, and
state-field mismatches. Schema checks and adversarial review reduce these risks
but do not establish a universal semantic correctness proof.
