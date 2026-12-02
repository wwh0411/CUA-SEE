#!/usr/bin/env python3

from __future__ import annotations

import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path


SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import analyze_diagnostic_coverage as coverage  # noqa: E402


class DiagnosticCoverageTests(unittest.TestCase):
    def write_taxonomy(self, root: Path, software: str = "app") -> Path:
        root.mkdir(parents=True, exist_ok=True)
        path = root / f"{software}.yaml"
        path.write_text(
            """Area:
  subcategories:
    LeafA:
      operations:
        - Op 1
        - Op 2
    LeafB:
      operations:
        - Op 3
"""
        )
        return path

    def write_profile(
        self,
        task_root: Path,
        task_id: str,
        round_id: str,
        dimension: str,
        intensity: int,
        features: list[tuple[str, str]],
        *,
        taxonomy_status: str = "grounded",
        actions: list[str] | None = None,
    ) -> Path:
        output_dir = task_root / f"{task_id}-{round_id}"
        output_dir.mkdir(parents=True, exist_ok=True)
        profile = {
            "schema_version": "diagnostic_capability_profile.v3",
            "round": round_id,
            "evol_id": f"{task_id}-{round_id}",
            "base_task_family": task_id,
            "software": "app",
            "primary_dimension": dimension,
            "realized_intensity": intensity,
            "source_dimension_scores": {item: 0 for item in coverage.DIMENSIONS},
            "dimension_scores": {
                item: intensity if item == dimension else 0 for item in coverage.DIMENSIONS
            },
            "feature_profile": {
                "taxonomy_status": taxonomy_status,
                "taxonomy_file": "app.yaml",
                "primary_feature": features[0][0] if features else None,
                "required_features": [
                    {"category": category, "operation": operation, "role": "primary"}
                    for category, operation in features
                ],
            },
            "action_profile": {
                "schema_version": "diagnostic_action_profile.v1",
                "measurement_scope": "required_exposure",
                "required_action_families": actions or ["click"],
            },
            "validity": {"evaluator_status": "pending_evolution"},
        }
        path = output_dir / "capability_profile.json"
        path.write_text(json.dumps(profile))
        return path

    def run_main(self, *args: str) -> int:
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            return coverage.main(list(args))

    def test_round_normalization_and_required_source(self) -> None:
        args = coverage.parse_args(["--agent", "kimi", "--round", "1"])
        self.assertEqual(args.agent, "kimi")
        self.assertEqual(args.round, "e1")
        self.assertEqual(args.root, coverage.DEFAULT_ROOT)
        self.assertEqual(args.taxonomy_dir, coverage.DEFAULT_TAXONOMY_DIR)

    def test_current_cumulative_and_new_coverage(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            task_root = base / "tasks"
            taxonomy_dir = base / "taxonomy"
            output_dir = base / "output"
            self.write_taxonomy(taxonomy_dir)
            self.write_profile(
                task_root,
                "a",
                "e1",
                "target_grounding",
                2,
                [("Area/LeafA", "Op 1")],
            )
            self.write_profile(
                task_root,
                "a",
                "e2",
                "target_grounding",
                2,
                [("Area/LeafA", "Op 1"), ("Area/LeafA", "Op 2")],
            )
            self.write_profile(
                task_root,
                "b",
                "e2",
                "procedure_following",
                3,
                [("Area/LeafB", "Op 3")],
            )

            rc = self.run_main(
                "--task-root",
                str(task_root),
                "--round",
                "e2",
                "--taxonomy-dir",
                str(taxonomy_dir),
                "--output-dir",
                str(output_dir),
            )
            self.assertEqual(rc, 0)
            summary = json.loads((output_dir / "coverage_summary.json").read_text())
            self.assertEqual(summary["current_round"]["task_count"], 2)
            self.assertEqual(summary["cumulative"]["task_count"], 3)
            e2 = summary["trend"][-1]
            self.assertEqual(e2["new_matched_feature_categories"], 1)
            self.assertEqual(e2["new_matched_feature_operations"], 2)
            self.assertEqual(e2["new_primary_cells"], 1)
            self.assertEqual(e2["cumulative_primary_cells"], 2)

    def test_taxonomy_match_is_exact_and_status_is_reported_separately(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            task_root = base / "tasks"
            taxonomy_dir = base / "taxonomy"
            output_dir = base / "output"
            self.write_taxonomy(taxonomy_dir)
            self.write_profile(
                task_root,
                "exact",
                "e1",
                "target_grounding",
                2,
                [("Area/LeafA", "Op 1")],
            )
            self.write_profile(
                task_root,
                "free",
                "e1",
                "procedure_following",
                3,
                [("Area/LeafA", "Op 2")],
                taxonomy_status="free_text",
            )
            self.write_profile(
                task_root,
                "space",
                "e1",
                "precision_control",
                3,
                [("Area/LeafB", "Op 3 ")],
            )
            rc = self.run_main(
                "--task-root",
                str(task_root),
                "--round",
                "e1",
                "--taxonomy-dir",
                str(taxonomy_dir),
                "--output-dir",
                str(output_dir),
            )
            self.assertEqual(rc, 0)
            cumulative = json.loads((output_dir / "coverage_summary.json").read_text())["cumulative"]
            self.assertEqual(len(cumulative["matched_feature_categories"]), 2)
            self.assertEqual(len(cumulative["matched_feature_operations"]), 1)
            self.assertEqual(len(cumulative["unmatched_feature_operations"]), 2)
            self.assertEqual(cumulative["taxonomy_status"]["free_text"], 1)

    def test_malformed_profile_is_reported_and_strict_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            task_root = base / "tasks"
            taxonomy_dir = base / "taxonomy"
            output_dir = base / "output"
            self.write_taxonomy(taxonomy_dir)
            self.write_profile(
                task_root,
                "valid",
                "e1",
                "target_grounding",
                2,
                [("Area/LeafA", "Op 1")],
            )
            broken_dir = task_root / "broken-e1"
            broken_dir.mkdir(parents=True)
            (broken_dir / "capability_profile.json").write_text("{not-json")

            rc = self.run_main(
                "--task-root",
                str(task_root),
                "--round",
                "e1",
                "--taxonomy-dir",
                str(taxonomy_dir),
                "--output-dir",
                str(output_dir),
            )
            self.assertEqual(rc, 0)
            summary = json.loads((output_dir / "coverage_summary.json").read_text())
            self.assertEqual(summary["data_quality"]["loader_schema_issue_count"], 1)
            self.assertEqual(
                summary["data_quality"]["loader_schema_issues"][0]["kind"], "invalid_json"
            )

            strict_output = base / "strict-output"
            rc = self.run_main(
                "--task-root",
                str(task_root),
                "--round",
                "e1",
                "--taxonomy-dir",
                str(taxonomy_dir),
                "--output-dir",
                str(strict_output),
                "--strict",
            )
            self.assertEqual(rc, 2)
            self.assertFalse(strict_output.exists())

    def test_outputs_are_complete_and_deterministic(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            task_root = base / "tasks"
            taxonomy_dir = base / "taxonomy"
            output_dir = base / "output"
            self.write_taxonomy(taxonomy_dir)
            self.write_profile(
                task_root,
                "a",
                "e1",
                "target_grounding",
                2,
                [("Area/LeafA", "Op 1")],
                actions=list(coverage.ACTION_FAMILIES),
            )
            argv = (
                "--task-root",
                str(task_root),
                "--round",
                "e1",
                "--taxonomy-dir",
                str(taxonomy_dir),
                "--output-dir",
                str(output_dir),
            )
            self.assertEqual(self.run_main(*argv), 0)
            filenames = (
                "coverage_summary.json",
                "feature_coverage.csv",
                "capability_coverage.csv",
                "coverage_report.md",
            )
            first = {name: (output_dir / name).read_bytes() for name in filenames}
            self.assertTrue(all(first.values()))
            self.assertEqual(self.run_main(*argv), 0)
            second = {name: (output_dir / name).read_bytes() for name in filenames}
            self.assertEqual(first, second)

    def test_round0_feature_map_produces_exact_growth_metrics(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            task_root = base / "tasks"
            taxonomy_dir = base / "taxonomy"
            output_dir = base / "output"
            map_path = base / "round0.jsonl"
            self.write_taxonomy(taxonomy_dir)
            self.write_profile(
                task_root,
                "a",
                "e1",
                "target_grounding",
                2,
                [("Area/LeafA", "Op 1"), ("Area/LeafB", "Op 3")],
            )
            self.write_profile(
                task_root,
                "b",
                "e1",
                "procedure_following",
                3,
                [("Area/LeafB", "Op 3")],
            )
            self.write_profile(
                task_root,
                "c",
                "e1",
                "feature_integration",
                4,
                [("Area/LeafA", "Op 2")],
            )
            entries = [
                {
                    "schema_version": "diagnostic_round0_feature_profile.v1",
                    "source_task_id": "a",
                    "software": "app",
                    "mapping_status": "mapped",
                    "required_features": [
                        {
                            "category": "Area/LeafA",
                            "operation": "Op 1",
                            "confidence": "high",
                        },
                        {
                            "category": "Area/LeafB",
                            "operation": "Op 3",
                            "confidence": "medium",
                        }
                    ],
                },
                {
                    "schema_version": "diagnostic_round0_feature_profile.v1",
                    "source_task_id": "b",
                    "software": "app",
                    "mapping_status": "uncovered",
                    "required_features": [],
                },
                {
                    "schema_version": "diagnostic_round0_feature_profile.v1",
                    "source_task_id": "c",
                    "software": "app",
                    "mapping_status": "infeasible",
                    "required_features": [],
                },
                {
                    "schema_version": "intentionally-invalid-but-out-of-scope",
                    "source_task_id": "other-campaign-task",
                    "software": "app",
                    "mapping_status": "mapped",
                    "required_features": "invalid",
                },
            ]
            map_path.write_text("".join(json.dumps(entry) + "\n" for entry in entries))
            rc = self.run_main(
                "--task-root",
                str(task_root),
                "--round",
                "e1",
                "--taxonomy-dir",
                str(taxonomy_dir),
                "--round0-feature-map",
                str(map_path),
                "--output-dir",
                str(output_dir),
                "--strict",
            )
            self.assertEqual(rc, 0)
            summary = json.loads((output_dir / "coverage_summary.json").read_text())
            strict = summary["round0_feature_comparison"]["strict_high_confidence"]
            self.assertEqual(strict["round0_category_count"], 1)
            self.assertEqual(strict["evolved_category_count"], 2)
            self.assertEqual(len(strict["new_categories"]), 1)
            self.assertEqual(len(strict["retained_categories"]), 1)
            self.assertEqual(len(strict["lost_categories"]), 0)
            comparison = summary["round0_feature_comparison"]
            inclusive = comparison["inclusive_high_and_medium"]
            self.assertEqual(len(inclusive["new_categories"]), 0)
            self.assertEqual(comparison["growth_bounds"]["category_new_count_lower"], 0)
            self.assertEqual(comparison["growth_bounds"]["category_new_count_upper"], 1)
            self.assertEqual(comparison["paired_valid_lineage_count"], 2)
            self.assertEqual(comparison["excluded_infeasible_lineage_count"], 1)
            self.assertEqual(comparison["feasibility_repair_descendants"]["category_count"], 1)
            self.assertEqual(summary["data_quality"]["loader_schema_issue_count"], 0)

    def test_explicit_missing_round0_map_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            task_root = base / "tasks"
            taxonomy_dir = base / "taxonomy"
            self.write_taxonomy(taxonomy_dir)
            self.write_profile(
                task_root,
                "a",
                "e1",
                "target_grounding",
                2,
                [("Area/LeafA", "Op 1")],
            )
            rc = self.run_main(
                "--task-root",
                str(task_root),
                "--round",
                "e1",
                "--taxonomy-dir",
                str(taxonomy_dir),
                "--round0-feature-map",
                str(base / "missing.jsonl"),
                "--strict",
            )
            self.assertEqual(rc, 2)


if __name__ == "__main__":
    unittest.main()
