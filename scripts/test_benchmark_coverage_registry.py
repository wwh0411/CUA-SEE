#!/usr/bin/env python3

from __future__ import annotations

import tempfile
import unittest
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import benchmark_coverage_registry as registry


FEATURE_CELL = {
    "software": "gimp",
    "category": "LayerManagement/LayerProperties",
    "operation": "Scale a layer",
}


class CoverageRegistryTests(unittest.TestCase):
    def test_claim_commit_and_round_inheritance(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            e0 = root / "e0.json"
            e1 = root / "e1.json"
            registry.initialize_registry(e0, "e0")
            claim = registry.claim_cell(
                e0,
                task_id="task-0",
                evol_id="task-0",
                surface="feature",
                cell=FEATURE_CELL,
            )["claim"]
            result = registry.commit_claim(
                e0,
                claim_id=claim["claim_id"],
                task_id="task-0",
                evol_id="task-0",
                artifact_dir="artifacts/task-0",
            )
            self.assertTrue(result["added"])
            inherited = registry.initialize_registry(e1, "e1", parent_registry=e0)
            self.assertEqual(inherited["summary"]["feature_total"], 1)
            self.assertEqual(inherited["summary"]["round_feature_additions"], 0)
            self.assertEqual(inherited["committed_cells"][0]["first_seen_round"], "e0")

    def test_duplicate_concurrent_claim_has_one_winner(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "registry.json"
            registry.initialize_registry(path, "e1")

            def claim(index: int) -> dict:
                return registry.claim_cell(
                    path,
                    task_id=f"task-{index}",
                    evol_id=f"task-{index}-e1",
                    surface="feature",
                    cell=FEATURE_CELL,
                )

            with ThreadPoolExecutor(max_workers=8) as executor:
                results = list(executor.map(claim, range(8)))
            self.assertEqual(sum(bool(result["ok"]) for result in results), 1)
            value = registry.read_registry(path)
            self.assertEqual(len(value["active_claims"]), 1)
            self.assertEqual(value["metrics"]["claim_conflicts"], 7)

    def test_same_capability_different_intensity_is_distinct(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "registry.json"
            registry.initialize_registry(path, "e1")
            results = [
                registry.claim_cell(
                    path,
                    task_id=f"task-{intensity}",
                    evol_id=f"task-{intensity}-e1",
                    surface="capability",
                    cell={"dimension": "precision_control", "intensity": intensity},
                )
                for intensity in (2, 3)
            ]
            self.assertTrue(all(result["ok"] for result in results))

    def test_release_is_idempotent(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "registry.json"
            registry.initialize_registry(path, "e1")
            registry.claim_cell(
                path,
                task_id="task-1",
                evol_id="task-1-e1",
                surface="feature",
                cell=FEATURE_CELL,
            )
            first = registry.release_claims(path, task_id="task-1")
            second = registry.release_claims(path, task_id="task-1")
            self.assertEqual(first["released"], 1)
            self.assertEqual(second["released"], 0)

    def test_legacy_mapping_uses_only_stable_dimensions(self) -> None:
        value = registry._diagnostic_scores(
            {
                "repetition_scale": 1,
                "value_precision": 2,
                "target_disambiguation": 3,
                "cross_feature_integration": 4,
                "operation_complexity": 5,
                "state_dependency": 5,
                "self_verification": 5,
            }
        )
        self.assertEqual(
            set(value),
            {
                "scale_consistency",
                "precision_control",
                "target_grounding",
                "feature_integration",
            },
        )

    def test_zero_intensity_is_not_a_coverage_cell(self) -> None:
        with self.assertRaises(ValueError):
            registry.canonical_cell(
                "capability", {"dimension": "precision_control", "intensity": 0}
            )

    def test_artifact_fallback_and_taxonomy_canonicalization(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            artifact = root / "task-e1"
            taxonomy_dir = root / "taxonomies"
            artifact.mkdir()
            taxonomy_dir.mkdir()
            (taxonomy_dir / "demo.yaml").write_text(
                "Area:\n  subcategories:\n    Group:\n      operations:\n        - Exact operation\n"
            )
            (artifact / "task_card.json").write_text(
                json.dumps(
                    {
                        "software": "demo",
                        "source_task_id": "task",
                        "evolved_task_id": "task-e1",
                        "taxonomy_coverage": {"source_covered": []},
                    }
                )
            )
            (artifact / "evolved_task.json").write_text(json.dumps({"snapshot": "demo"}))
            (artifact / "capability_profile.json").write_text(
                json.dumps(
                    {
                        "taxonomy_coverage": {
                            "source_covered": ["Legacy > Exact operation"],
                            "evolved_covered": [
                                {"category": "Legacy/Name", "operation": "Exact operation"}
                            ],
                        },
                        "scores": {
                            "source": {"value_precision": 2},
                            "evolved": {"value_precision": 3},
                        },
                    }
                )
            )
            value = registry.extract_artifact_coverage(
                artifact, "source", taxonomy_dir=taxonomy_dir
            )
            cells = {(surface, tuple(cell.values())) for surface, cell in value["cells"]}
            self.assertIn(
                ("feature", ("demo", "Area/Group", "Exact operation")), cells
            )
            self.assertIn(("capability", ("precision_control", 2)), cells)
            self.assertEqual(len(value["normalization"]), 1)


if __name__ == "__main__":
    unittest.main()
