from loom_evolve.selection_ablation import matched_ablation


def pool():
    return [
        {"candidate_id": "a", "score": 0.9, "cell": "x", "island": 0},
        {"candidate_id": "b", "score": 0.8, "cell": "x", "island": 0},
        {"candidate_id": "c", "score": 0.7, "cell": "y", "island": 1},
        {"candidate_id": "d", "score": 0.6, "cell": "z", "island": 1},
    ]


def kwargs():
    return {
        "count": 2,
        "seed": 17,
        "budget": {"evaluations": 8, "cost": 2.5},
        "score": lambda item: item["score"],
        "descriptor": lambda item: item["cell"],
        "island": lambda item: item["island"],
    }


def test_matched_configuration_is_identical_for_every_arm():
    result = matched_ablation(pool(), **kwargs())

    assert {arm.seed for arm in result.arms} == {17}
    assert all(arm.budget == {"evaluations": 8, "cost": 2.5} for arm in result.arms)
    assert {arm.candidate_pool_fingerprint for arm in result.arms} == {result.matched["candidate_pool_fingerprint"]}
    assert {len(arm.selected) for arm in result.arms} == {2}


def test_component_switches_change_selection_behavior():
    result = matched_ablation(pool(), **kwargs())
    arms = result.by_arm()

    assert arms["greedy"].selected_ids == ("a", "b")
    assert arms["map_elites"].component_switches["archive_or_diversity"] is True
    assert len({arms["map_elites"].selected[0]["cell"], arms["map_elites"].selected[1]["cell"]}) == 2
    assert arms["random"].component_switches["selection_pressure"] is False
    assert arms["random"].selected_ids != arms["greedy"].selected_ids


def test_repeated_run_is_replayable():
    first = matched_ablation(pool(), **kwargs())
    second = matched_ablation(pool(), **kwargs())

    assert first == second
