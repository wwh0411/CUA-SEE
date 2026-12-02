from __future__ import annotations

import json
import sys
import tempfile
import unittest
from argparse import Namespace
from pathlib import Path
from unittest.mock import patch

import run_verifier_evolver_parallel_codex as runner


def write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")


def task(task_id: str = "source-e1", software: str = "gimp", round_name: str = "e1") -> dict:
    return {
        "id": task_id,
        "snapshot": "base_setup" if software == "vlc" else software,
        "related_apps": [software],
        "instruction": "Apply the target change exactly.",
        "original_task": {"id": "source", "instruction": "Apply the source change."},
        "diagnostic_design": {"round": round_name},
        "capability_profile": {"round": round_name, "software": software},
        "evaluator": {
            "status": "pending_evolution",
            "requirements": ["Requirement A", "Requirement B"],
        },
    }


class SchemaTests(unittest.TestCase):
    def test_runner_adds_project_root_for_dynamic_state_hook_validation(self):
        self.assertIn(str(runner.PROJECT_ROOT), sys.path)

    def test_diagnostic_schema_resolution(self):
        data = task(software="libreoffice calc")
        self.assertEqual(runner.task_software(data), "libreoffice_calc")
        self.assertEqual(runner.task_round(data, data["id"]), "e1")
        self.assertEqual(
            runner.authoritative_requirements(data), ("Requirement A", "Requirement B")
        )

    def test_base_setup_uses_related_app(self):
        data = task(software="vlc")
        data["capability_profile"].pop("software")
        self.assertEqual(runner.task_software(data), "vlc")

    def test_evaluator_requirements_beat_legacy_analysis(self):
        data = task()
        data["evolution_analysis"] = {"new_operations_required": ["legacy"]}
        self.assertEqual(
            runner.authoritative_requirements(data), ("Requirement A", "Requirement B")
        )

    def test_discovery_is_round_scoped(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in ("one-e1", "two-e2"):
                write_json(root / name / "evolved_task.json", task(name, round_name=name[-2:]))
            args = Namespace(task_json=[], task_root=str(root), round="e1")
            paths = runner.discover_task_paths(args)
            self.assertEqual([path.parent.name for path in paths], ["one-e1"])


class SourceLookupTests(unittest.TestCase):
    def test_previous_round_exact_task_id(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            verifier = root / "runs_r1" / "gimp" / "source-dir" / "01_verifier.py"
            verifier.parent.mkdir(parents=True)
            verifier.write_text("TASK_ID = 'source-e1'\n", encoding="utf-8")
            data = task(task_id="source-e2", round_name="e2")
            data["original_task"]["id"] = "source-e1"
            found, reason = runner.locate_source_verifier(data, "gimp", "e2", root)
            self.assertEqual(found, verifier.resolve())
            self.assertEqual(reason, "exact TASK_ID match")

    def test_lineage_requires_instruction_overlap(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source_instruction = 'Copy the Revenue column and header to a new sheet named Sheet2.'
            data = task(software="libreoffice_calc")
            data["original_task"] = {"id": "uuid", "instruction": source_instruction}

            good = root / "runs" / "libreoffice_calc" / "good"
            bad = root / "runs" / "libreoffice_calc" / "bad"
            for directory in (good, bad):
                directory.mkdir(parents=True)
                (directory / "01_verifier.py").write_text(
                    f"TASK_ID = '{directory.name}'\n", encoding="utf-8"
                )
            write_json(
                good / "task_entry.json",
                {
                    "setup_handle": "uuid",
                    "instruction": "Create Sheet2 and copy the Revenue header and column into it.",
                },
            )
            write_json(
                bad / "task_entry.json",
                {"setup_handle": "uuid", "instruction": "Export the workbook as a PDF."},
            )
            found, reason = runner.locate_source_verifier(
                data, "libreoffice_calc", "e1", root
            )
            self.assertEqual(found, (good / "01_verifier.py").resolve())
            self.assertIn("lineage match", reason)

    def test_diagnostic_e1_uses_canonical_runs_r0_uuid_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            diagnostic_root = root / "synthesis_diagnose"
            verifier = (
                diagnostic_root
                / "runs_r0"
                / "gimp"
                / "source"
                / "01_verifier.py"
            )
            verifier.parent.mkdir(parents=True)
            verifier.write_text("TASK_ID = 'source'\n", encoding="utf-8")
            found, reason = runner.locate_source_verifier(
                task(),
                "gimp",
                "e1",
                root / "synthesis",
                diagnostic_runs_root=diagnostic_root,
                diagnostic=True,
            )
            self.assertEqual(found, verifier.resolve())
            self.assertEqual(reason, "diagnostic runs_r0 source UUID path")

    def test_diagnostic_e1_rejects_round0_task_id_mismatch(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            diagnostic_root = root / "synthesis_diagnose"
            verifier = (
                diagnostic_root
                / "runs_r0"
                / "gimp"
                / "source"
                / "01_verifier.py"
            )
            verifier.parent.mkdir(parents=True)
            verifier.write_text("TASK_ID = 'wrong'\n", encoding="utf-8")
            found, reason = runner.locate_source_verifier(
                task(),
                "gimp",
                "e1",
                root / "synthesis",
                diagnostic_runs_root=diagnostic_root,
                diagnostic=True,
            )
            self.assertIsNone(found)
            self.assertIn("TASK_ID mismatch", reason)

    def test_diagnostic_e1_accepts_legacy_round0_without_task_id_at_canonical_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            diagnostic_root = root / "synthesis_diagnose"
            verifier = (
                diagnostic_root
                / "runs_r0"
                / "gimp"
                / "source"
                / "01_verifier.py"
            )
            verifier.parent.mkdir(parents=True)
            verifier.write_text("CHECKPOINTS = []\n", encoding="utf-8")
            found, reason = runner.locate_source_verifier(
                task(),
                "gimp",
                "e1",
                root / "synthesis",
                diagnostic_runs_root=diagnostic_root,
                diagnostic=True,
            )
            self.assertEqual(found, verifier.resolve())
            self.assertIn("legacy verifier without TASK_ID", reason)

    def test_diagnostic_e2_inherits_previous_round(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            diagnostic_root = root / "synthesis_diagnose"
            verifier = (
                diagnostic_root
                / "runs_r1"
                / "gimp"
                / "source-e1"
                / "01_verifier.py"
            )
            verifier.parent.mkdir(parents=True)
            verifier.write_text("TASK_ID = 'source-e1'\n", encoding="utf-8")
            data = task(task_id="source-e2", round_name="e2")
            data["original_task"]["id"] = "source-e1"
            found, reason = runner.locate_source_verifier(
                data,
                "gimp",
                "e2",
                root / "synthesis",
                diagnostic_runs_root=diagnostic_root,
                diagnostic=True,
            )
            self.assertEqual(found, verifier.resolve())
            self.assertEqual(reason, "previous diagnostic round exact TASK_ID match")

    def test_diagnostic_e2_normalizes_agent_prefixed_uuid_lineage(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            diagnostic_root = root / "synthesis_diagnose"
            source_id = "030eeff7-b492-4218-b312-701ec99ee0cc-e1"
            verifier = (
                diagnostic_root
                / "runs_r1"
                / "gimp"
                / source_id
                / "01_verifier.py"
            )
            verifier.parent.mkdir(parents=True)
            verifier.write_text(f"TASK_ID = {source_id!r}\n", encoding="utf-8")
            data = task(task_id="kimi-030eeff7-b492-4218-b312-701ec99ee0cc-e2", round_name="e2")
            data["original_task"]["id"] = f"kimi-{source_id}"
            found, reason = runner.locate_source_verifier(
                data,
                "gimp",
                "e2",
                root / "synthesis",
                diagnostic_runs_root=diagnostic_root,
                diagnostic=True,
            )
            self.assertEqual(found, verifier.resolve())
            self.assertIn("agent prefix normalized", reason)

    def test_weak_lineage_match_is_not_eligible_source(self):
        entry = {"setup_handle": "uuid", "instruction": "Export the workbook as a PDF."}
        score = runner.task_entry_source_score(
            entry,
            "uuid",
            "Build a pivot table with promotion names and total revenue.",
        )
        self.assertEqual(score, -1.0)


class ContractTests(unittest.TestCase):
    def test_checkpoint_contract(self):
        with tempfile.TemporaryDirectory() as tmp:
            verifier = Path(tmp) / "01_verifier.py"
            verifier.write_text(
                "TASK_ID = 'target-e1'\n"
                "TERMINAL_EVALUATOR = 'state_hook'\n"
                "def cp_value(state: dict):\n    return None\n"
                "CHECKPOINTS = [('cp_value', cp_value)]\n",
                encoding="utf-8",
            )
            ok, names, message = runner.checkpoint_contract(verifier, "target-e1")
            self.assertTrue(ok, message)
            self.assertEqual(names, ["cp_value"])

    def test_checkpoint_contract_rejects_wrong_task_id(self):
        with tempfile.TemporaryDirectory() as tmp:
            verifier = Path(tmp) / "01_verifier.py"
            verifier.write_text(
                "TASK_ID = 'wrong'\n"
                "TERMINAL_EVALUATOR = 'state_hook'\n"
                "def cp_value(state: dict):\n    return None\n"
                "CHECKPOINTS = [('cp_value', cp_value)]\n",
                encoding="utf-8",
            )
            ok, _, message = runner.checkpoint_contract(verifier, "target-e1")
            self.assertFalse(ok)
            self.assertIn("TASK_ID expected", message)

    def test_checkpoint_contract_rejects_inherited_native_terminal_evaluator(self):
        with tempfile.TemporaryDirectory() as tmp:
            verifier = Path(tmp) / "01_verifier.py"
            verifier.write_text(
                "TASK_ID = 'target-e1'\n"
                "TERMINAL_EVALUATOR = 'native_osworld'\n"
                "def cp_value(state: dict):\n    return None\n"
                "CHECKPOINTS = [('cp_value', cp_value)]\n",
                encoding="utf-8",
            )
            ok, _, message = runner.checkpoint_contract(verifier, "target-e1")
            self.assertFalse(ok)
            self.assertIn("must be 'state_hook'", message)

    def test_prompt_is_single_task_and_preserves_requirements(self):
        spec = runner.TaskSpec(
            task_json="/tmp/task/evolved_task.json",
            task_id="target-e1",
            source_task_id="source",
            source_instruction="old",
            instruction="new",
            software="gimp",
            round="e1",
            requirements=("A", "B"),
            source_verifier_path=None,
            source_evaluator_path=None,
            source_lookup="no state-hook source verifier",
            output_dir="/tmp/out",
        )
        prompt = runner.build_prompt(spec, None)
        self.assertIn("exactly ONE task", prompt)
        self.assertIn("source_verifier_path = NONE", prompt)
        self.assertIn("2 authoritative evaluator.requirements", prompt)
        self.assertIn("Never generate a verifier from scratch", prompt)
        self.assertIn("Do not scan", prompt)
        self.assertIn("do not assume jq is installed", prompt)
        self.assertIn("coverage_mode=partial", prompt)
        self.assertIn("zero meaningful checkpoints", prompt)

    def test_missing_source_writes_terminal_error_without_verifier(self):
        with tempfile.TemporaryDirectory() as tmp:
            spec = runner.TaskSpec(
                task_json="/tmp/task/evolved_task.json",
                task_id="target-e1",
                source_task_id="source",
                source_instruction="old",
                instruction="new",
                software="gimp",
                round="e1",
                requirements=("A", "B"),
                source_verifier_path=None,
                source_evaluator_path=None,
                source_lookup="diagnostic runs_r0 source verifier not found",
                output_dir=str(Path(tmp) / "out"),
            )
            result = runner.write_missing_source_result(spec)
            self.assertEqual(result["status"], "error")
            self.assertEqual(result["mode"], "evolve")
            self.assertEqual(result["error_code"], "missing_source_verifier")
            self.assertFalse(Path(spec.output_dir, "01_verifier.py").exists())
            inspected = runner.inspect_output(spec, require_static=False)
            self.assertTrue(inspected["terminal"])
            self.assertFalse(inspected["ready"])

    def test_partial_coverage_ready_output_is_rollout_ready(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "out"
            out.mkdir()
            (out / "01_verifier.py").write_text(
                "TASK_ID = 'target-e1'\n"
                "TERMINAL_EVALUATOR = 'state_hook'\n"
                "def cp_observable(state: dict):\n    return None\n"
                "CHECKPOINTS = [('cp_observable', cp_observable)]\n",
                encoding="utf-8",
            )
            write_json(
                out / runner.RESULT_FILENAME,
                {
                    "task_id": "target-e1",
                    "status": "ready",
                    "coverage_mode": "partial",
                    "requirements_total": 2,
                    "requirements_covered": 1,
                    "unverifiable_requirements": ["Requirement B"],
                },
            )
            spec = runner.TaskSpec(
                task_json="/tmp/task/evolved_task.json",
                task_id="target-e1",
                source_task_id="source",
                source_instruction="old",
                instruction="new",
                software="gimp",
                round="e1",
                requirements=("Requirement A", "Requirement B"),
                source_verifier_path="/tmp/source.py",
                source_evaluator_path=None,
                source_lookup="test",
                output_dir=str(out),
            )
            inspected = runner.inspect_output(spec, require_static=False)
            self.assertTrue(inspected["terminal"])
            self.assertTrue(inspected["ready"])
            self.assertEqual(inspected["result"]["coverage_mode"], "partial")

    def test_missing_result_is_recovered_only_from_complete_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "out"
            out.mkdir()
            (out / "01_verifier.py").write_text(
                "TASK_ID = 'target-e1'\n"
                "TERMINAL_EVALUATOR = 'state_hook'\n"
                "def cp_observable(state: dict):\n    return None\n"
                "CHECKPOINTS = [('cp_observable', cp_observable)]\n",
                encoding="utf-8",
            )
            (out / runner.REPORT_FILENAME).write_text(
                "# Report\n\n"
                "| # | Requirement | Observable state | Checkpoint | Status |\n"
                "|---|-------------|------------------|------------|--------|\n"
                "| 1 | Requirement A | state.a | cp_observable | covered |\n"
                "| 2 | Requirement B | unavailable | none | unverifiable |\n",
                encoding="utf-8",
            )
            spec = runner.TaskSpec(
                task_json="/tmp/task/evolved_task.json",
                task_id="target-e1",
                source_task_id="source",
                source_instruction="old",
                instruction="new",
                software="gimp",
                round="e1",
                requirements=("Requirement A", "Requirement B"),
                source_verifier_path="/tmp/source.py",
                source_evaluator_path=None,
                source_lookup="test",
                output_dir=str(out),
            )
            inspected = runner.inspect_output(spec, require_static=True)
            self.assertTrue(inspected["terminal"])
            self.assertTrue(inspected["ready"])
            self.assertTrue(inspected["recovered_result"])
            result = json.loads((out / runner.RESULT_FILENAME).read_text(encoding="utf-8"))
            self.assertEqual(result["coverage_mode"], "partial")
            self.assertEqual(result["requirements_covered"], 1)
            self.assertTrue(result["recovered_by_batch_runner"])

    def test_missing_result_with_incomplete_report_stays_non_terminal(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "out"
            out.mkdir()
            (out / "01_verifier.py").write_text(
                "TASK_ID = 'target-e1'\n"
                "TERMINAL_EVALUATOR = 'state_hook'\n"
                "def cp_observable(state: dict):\n    return None\n"
                "CHECKPOINTS = [('cp_observable', cp_observable)]\n",
                encoding="utf-8",
            )
            (out / runner.REPORT_FILENAME).write_text("Validation pending.\n", encoding="utf-8")
            spec = runner.TaskSpec(
                task_json="/tmp/task/evolved_task.json",
                task_id="target-e1",
                source_task_id="source",
                source_instruction="old",
                instruction="new",
                software="gimp",
                round="e1",
                requirements=("Requirement A",),
                source_verifier_path="/tmp/source.py",
                source_evaluator_path=None,
                source_lookup="test",
                output_dir=str(out),
            )
            inspected = runner.inspect_output(spec, require_static=True)
            self.assertFalse(inspected["terminal"])
            self.assertEqual(inspected["status"], "missing_result")
            self.assertFalse((out / runner.RESULT_FILENAME).exists())

    def test_missing_source_run_does_not_launch_codex(self):
        with tempfile.TemporaryDirectory() as tmp:
            spec = runner.TaskSpec(
                task_json="/tmp/task/evolved_task.json",
                task_id="target-e1",
                source_task_id="source",
                source_instruction="old",
                instruction="new",
                software="gimp",
                round="e1",
                requirements=("A",),
                source_verifier_path=None,
                source_evaluator_path=None,
                source_lookup="missing",
                output_dir=str(Path(tmp) / "runs_r1" / "gimp" / "target-e1"),
            )
            status_path = Path(tmp) / "runs_r1" / runner.STATUS_FILENAME
            with patch.object(
                runner.codex_runtime,
                "run_codex_job",
                side_effect=AssertionError("Codex must not be launched"),
            ):
                record = runner.run_one(spec, Namespace(), status_path)
            self.assertEqual(record["error_code"], "missing_source_verifier")
            self.assertEqual(record["usage"], {})


class ArgumentTests(unittest.TestCase):
    def test_agent_derives_diagnostic_layout(self):
        args = runner.parse_args(
            [
                "--agent",
                "Gemini",
                "--round",
                "e2",
                "--backend",
                "codex-subscription",
                "--codex-home",
                "/tmp/codex-home",
            ]
        )
        self.assertEqual(args.agent, "gemini")
        self.assertEqual(args.task_root, "evolve_diagnose/gemini/e2/tasks")
        self.assertEqual(
            args.diagnostic_runs_root, "state_hooks/synthesis_diagnose/gemini"
        )
        self.assertEqual(args.out_root, "state_hooks/synthesis_diagnose/gemini/runs_r2")

    def test_agent_keeps_explicit_path_overrides(self):
        args = runner.parse_args(
            [
                "--agent",
                "seed",
                "--round",
                "e1",
                "--task-root",
                "/tmp/tasks",
                "--diagnostic-runs-root",
                "/tmp/runs",
                "--out-root",
                "/tmp/output",
            ]
        )
        self.assertEqual(args.task_root, "/tmp/tasks")
        self.assertEqual(args.diagnostic_runs_root, "/tmp/runs")
        self.assertEqual(args.out_root, "/tmp/output")

    def test_agent_rejects_path_components(self):
        with self.assertRaises(SystemExit):
            runner.parse_args(["--agent", "../gemini", "--round", "e1"])

    def test_subscription_args(self):
        args = runner.parse_args(
            [
                "--round",
                "e1",
                "--backend",
                "codex-subscription",
                "--codex-home",
                "/tmp/codex-home",
            ]
        )
        self.assertEqual(args.backend, "codex-subscription")
        self.assertEqual(args.diagnostic_runs_root, "state_hooks/synthesis_diagnose")

    def test_backend_mixing_is_rejected(self):
        with self.assertRaises(SystemExit):
            runner.parse_args(
                [
                    "--round",
                    "e1",
                    "--backend",
                    "openai-api",
                    "--codex-home",
                    "/tmp/codex-home",
                ]
            )


if __name__ == "__main__":
    unittest.main()
