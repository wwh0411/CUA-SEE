import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


SCRIPT = Path(__file__).with_name("run_task_evolver_parallel_codex.py")
SPEC = importlib.util.spec_from_file_location("task_evolver_codex", SCRIPT)
MODULE = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(MODULE)


class TrajectoryCheckpointScoreTest(unittest.TestCase):
    def _write_run(
        self,
        root: Path,
        task_id: str,
        run_name: str,
        terminal_score: float,
        checkpoints: list[dict] | None,
        mtime: float,
    ) -> Path:
        run = root / task_id / run_name
        run.mkdir(parents=True)
        (run / "result.txt").write_text(f"{terminal_score}\n")
        (run / "traj.json").write_text(
            json.dumps({"0": {"traj": [{"task_goal": "test goal"}]}})
        )
        if checkpoints is not None:
            (run / "checkpoints.jsonl").write_text(
                "".join(json.dumps(row) + "\n" for row in checkpoints)
            )
        os.utime(run / "result.txt", (mtime, mtime))
        os.utime(run / "traj.json", (mtime, mtime))
        return run

    def test_checkpoint_max_overrides_regressed_terminal_score(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._write_run(
                root,
                "task-e1",
                "run",
                0.0,
                [
                    {"step_num": 1, "ok": True, "score": 0.5},
                    {"step_num": 2, "ok": True, "score": 1.0},
                    {"step_num": 3, "ok": False},
                ],
                10,
            )
            record = MODULE.scan_local(str(root))[0]
            self.assertEqual(record["score"], 1.0)
            self.assertEqual(record["terminal_score"], 0.0)
            self.assertEqual(record["score_source"], "checkpoint_max")
            self.assertEqual(record["best_step"], 2)
            self.assertEqual(record["probe_health"], "healthy")
            self.assertEqual(record["probe_ok_count"], 2)
            self.assertEqual(record["probe_error_count"], 1)

    def test_all_failed_probe_is_explicit_not_clean_evidence(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._write_run(
                root,
                "task-e1",
                "run",
                0.0,
                [{"step_num": 1, "ok": False}, {"step_num": 2, "ok": False}],
                10,
            )
            record = MODULE.scan_local(str(root))[0]
            self.assertEqual(record["score"], 0.0)
            self.assertEqual(record["probe_health"], "all_failed")
            self.assertEqual(record["probe_ok_count"], 0)
            self.assertEqual(record["probe_error_count"], 2)

    def test_terminal_score_after_last_action_can_exceed_checkpoints(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._write_run(
                root,
                "task-e1",
                "run",
                1.0,
                [{"step_num": 1, "ok": True, "score": 0.0}],
                10,
            )
            record = MODULE.scan_local(str(root))[0]
            self.assertEqual(record["score"], 1.0)
            self.assertEqual(record["terminal_score"], 1.0)
            self.assertEqual(record["score_source"], "terminal_max")
            self.assertIsNone(record["best_step"])

    def test_latest_healthy_replicate_wins_instead_of_highest_score(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            old = self._write_run(
                root,
                "task-e1",
                "old",
                1.0,
                [{"step_num": 1, "ok": True, "score": 1.0}],
                10,
            )
            new = self._write_run(
                root,
                "task-e1",
                "new",
                0.0,
                [{"step_num": 1, "ok": True, "score": 0.0}],
                20,
            )
            record = MODULE.scan_local(str(root))[0]
            self.assertEqual(Path(record["task_path"]), new)
            self.assertNotEqual(Path(record["task_path"]), old)
            self.assertEqual(record["score"], 0.0)

    def test_healthy_replicate_beats_newer_all_failed_probe(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            healthy = self._write_run(
                root,
                "task-e1",
                "healthy",
                0.5,
                [{"step_num": 1, "ok": True, "score": 0.5}],
                10,
            )
            self._write_run(
                root,
                "task-e1",
                "broken-newer",
                0.0,
                [{"step_num": 1, "ok": False}],
                20,
            )
            record = MODULE.scan_local(str(root))[0]
            self.assertEqual(Path(record["task_path"]), healthy)
            self.assertEqual(record["score"], 0.5)

    def test_missing_checkpoint_file_falls_back_to_terminal_score(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._write_run(root, "task-e1", "run", 0.75, None, 10)
            record = MODULE.scan_local(str(root))[0]
            self.assertEqual(record["score"], 0.75)
            self.assertEqual(record["score_source"], "terminal_result")
            self.assertEqual(record["probe_health"], "missing")

    def test_remote_scan_script_matches_local_semantics(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._write_run(
                root,
                "task-e1",
                "run",
                0.0,
                [{"step_num": 1, "ok": True, "score": 1.0}],
                10,
            )
            proc = subprocess.run(
                [sys.executable, "-c", MODULE.SCAN_SCRIPT, str(root)],
                check=True,
                capture_output=True,
                text=True,
            )
            remote_record = json.loads(proc.stdout.strip())
            local_record = MODULE.scan_local(str(root))[0]
            self.assertEqual(remote_record, local_record)


if __name__ == "__main__":
    unittest.main()
