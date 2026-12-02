from pathlib import Path

from osgym_evolve.io_utils import read_object
from osgym_evolve.semantic_gate import compare_semantics


ROOT = Path(__file__).resolve().parents[1]


def test_difficulty_sample_passes():
    sample = ROOT / "samples/calc_precision_growth"
    result = compare_semantics(
        read_object(sample / "source_task.json"),
        read_object(sample / "expected_evolved_task.json"),
    )
    assert result.passed, result.errors
    assert any("precision_digits" in row for row in result.independent_growth_evidence)


def test_coverage_sample_passes():
    sample = ROOT / "samples/writer_coverage_growth"
    result = compare_semantics(
        read_object(sample / "source_task.json"),
        read_object(sample / "expected_evolved_task.json"),
    )
    assert result.passed, result.errors
    assert result.added_obligations == ["writer.report_footnote"]


def test_horizontal_transfer_is_rejected_despite_self_declaration():
    sample = ROOT / "samples/invalid_horizontal_transfer"
    result = compare_semantics(
        read_object(sample / "source_task.json"),
        read_object(sample / "bad_evolved_task.json"),
    )
    assert not result.passed
    assert any("no independent strength increase" in error for error in result.errors)

