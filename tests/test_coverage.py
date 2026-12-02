from osgym_evolve import coverage


def test_claim_release_commit(tmp_path):
    registry = tmp_path / "coverage.json"
    coverage.initialize(registry, "e1")
    first = coverage.claim(
        registry,
        task_id="task-a",
        evol_id="task-a-e1",
        surface="capability",
        cell={"dimension": "precision_control", "intensity": 3},
    )
    assert first["ok"]
    duplicate = coverage.claim(
        registry,
        task_id="task-b",
        evol_id="task-b-e1",
        surface="capability",
        cell={"dimension": "precision_control", "intensity": 3},
    )
    assert duplicate["status"] == "already_claimed"
    assert coverage.release(registry, claim_id=first["claim"]["claim_id"])["ok"]
    second = coverage.claim(
        registry,
        task_id="task-b",
        evol_id="task-b-e1",
        surface="capability",
        cell={"dimension": "precision_control", "intensity": 3},
    )
    committed = coverage.commit(registry, claim_id=second["claim"]["claim_id"])
    assert committed["status"] == "committed"
    assert coverage.read_registry(registry)["summary"]["capability_total"] == 1

