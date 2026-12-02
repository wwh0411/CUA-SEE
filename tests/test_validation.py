import copy
import json
from pathlib import Path

from osgym_evolve import capability_schema
from osgym_evolve.io_utils import read_object
from osgym_evolve.validation import validate_output


ROOT = Path(__file__).resolve().parents[1]


def test_strict_five_artifact_validation_with_semantic_gate(tmp_path):
    sample = ROOT / "samples/calc_precision_growth"
    source = read_object(sample / "source_task.json")
    evolved = read_object(sample / "expected_evolved_task.json")
    gate = {
        "schema_version": "benchmark_growth_gate.v2",
        "policy_version": "benchmark-objectives-v3",
        "growth_mode": "difficulty",
        "lineage_anchor": {
            "source_core": "enter revenue values and calculate a dependent formula",
            "evolved_expression": "enter more precise revenue values and calculate two formulas",
            "preserved": True,
        },
        "difficulty_growth": True,
        "difficulty_non_regression": True,
        "difficulty_net_movement": 1,
        "positive_capability_deltas": ["precision_control"],
        "negative_capability_deltas": [],
        "accepted_tradeoffs": [],
        "coverage_growth": False,
        "taxonomy_coverage_delta_count": 0,
        "capability_coverage_delta_count": 0,
        "transfer_mapping": None,
        "coverage_registry_claim": None,
    }
    evolved.update(
        cohort_design={
            "schema_version": "benchmark_evolution_design.v2",
            "evidence_policy_version": "benchmark-objectives-v3",
            "selected_growth_mode": "difficulty",
        },
        benchmark_gate=gate,
    )
    zero = {dimension: 0 for dimension in capability_schema.DIMENSIONS}
    source_scores = dict(zero)
    source_scores["precision_control"] = 1
    evolved_scores = dict(zero)
    evolved_scores["precision_control"] = 2
    deltas = {
        dimension: evolved_scores[dimension] - source_scores[dimension]
        for dimension in capability_schema.DIMENSIONS
    }
    profile = {
        "schema_version": "benchmark_capability_profile.v2",
        "provenance": {
            "pipeline": "benchmark_evolution",
            "profile_source": "native",
            "scoring_method": "instruction_config_verifier_rubric_anchor",
        },
        "rubric_version": "capability-rubric.v1",
        "source_scores": source_scores,
        "evolved_scores": evolved_scores,
        "deltas": deltas,
        "scoring_evidence": capability_schema.scoring_contract(),
        "legacy_scores": None,
    }
    cohort = {
        "schema_version": "cohort_task_analysis.v1",
        "clean_agents": ["kimi", "seed", "gemini"],
        "eligibility": {
            "policy_version": "benchmark-objectives-v3",
            "eligible": True,
        },
    }
    card = {
        "selected_candidate_type": "difficulty",
        "software": "libreoffice_calc",
        "coverage_delta": [],
        "capability_coverage_delta": [],
        "benchmark_gate": copy.deepcopy(gate),
    }
    values = {
        "evolved_task.json": evolved,
        "capability_profile.json": profile,
        "cohort_analysis.json": cohort,
        "task_card.json": card,
    }
    for name, value in values.items():
        (tmp_path / name).write_text(json.dumps(value))
    (tmp_path / "analysis.md").write_text("# Cohort analysis\n\n| Agent | Outcome |\n")
    result = validate_output(tmp_path, source_task=source)
    assert result.passed, result.errors
    assert result.semantic_gate["status"] == "pass"
