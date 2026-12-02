from pathlib import Path

from osgym_evolve.evidence import join_cohort, normalize_run, scan_shared_root


ROOT = Path(__file__).resolve().parents[1]


def test_scan_and_join_preserves_all_agents():
    observations = scan_shared_root(
        ROOT / "tests/fixtures/synthetic_cohort", target_round="e1"
    )
    assert {agent: len(rows) for agent, rows in observations.items()} == {
        "kimi": 1,
        "seed": 1,
        "gemini": 1,
    }
    joined = join_cohort(observations)
    assert len(joined) == 1
    assert joined[0]["episode_count"] == 3
    assert joined[0]["clean_agents"] == ["gemini", "kimi", "seed"]
    assert joined[0]["outcome_counts"]["pass"] == 1
    assert joined[0]["outcome_counts"]["partial"] == 1
    assert joined[0]["outcome_counts"]["fail"] == 1


def test_valid_zero_is_clean(tmp_path):
    run = tmp_path / "run"
    run.mkdir()
    (run / "result.txt").write_text("0\n")
    (run / "traj.json").write_text('[{"task_goal":"x","action":{"action_type":"finished"}}]')
    (run / "checkpoints.jsonl").write_text('{"ok":true,"passed":false}\n')
    row = normalize_run("task", run, agent_id="agent")
    assert row["clean"] is True
    assert row["outcome_class"] == "fail"


def test_checkpoint_runtime_error_is_confounded(tmp_path):
    run = tmp_path / "run"
    run.mkdir()
    (run / "result.txt").write_text("0\n")
    (run / "traj.json").write_text('[{"task_goal":"x","action":{"action_type":"finished"}}]')
    (run / "checkpoints.jsonl").write_text('{"ok":false,"error":"adapter failed"}\n')
    row = normalize_run("task", run, agent_id="agent")
    assert row["clean"] is False
    assert row["outcome_class"] == "confounded"


def test_failed_setup_preflight_is_not_clean(tmp_path):
    run = tmp_path / "run"
    run.mkdir()
    (run / "result.txt").write_text("1\n")
    (run / "traj.json").write_text('[{"task_goal":"x","action":{"action_type":"finished"}}]')
    (run / "checkpoints.jsonl").write_text('{"ok":true,"passed":true}\n')
    (run / "setup_preflight.json").write_text('{"ok":false,"reason":"missing source image"}\n')
    row = normalize_run("task", run, agent_id="agent")
    assert row["clean"] is False
    assert row["validity"]["setup"] == "invalid"

