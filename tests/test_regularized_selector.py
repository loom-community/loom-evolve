from loom.workflow import NodeBase, WorkflowSpec

from loom_evolve.genotype import Candidate
from loom_evolve.regularized_selector import (
    RegularizedSelector,
    SelectionPolicy,
    structural_novelty,
)
from loom_evolve.selector import Fitness


def make_spec():
    return WorkflowSpec(
        name="selector-test",
        nodes=[NodeBase(id="answer", type="llm", config={"prompt": {"user": "answer"}})],
        edges=[],
        entry="answer",
    )


def fitness(candidate, score, cost=100.0, steps=10.0):
    return Fitness(candidate, score, cost, steps, score)


def test_historical_floor_rejects_candidate_even_when_above_incumbent():
    seed = Candidate(make_spec(), {"max_steps": 10})
    child = Candidate(make_spec(), {"max_steps": 11}, parent_ids=(seed.candidate_id,))
    decision = RegularizedSelector().judge(fitness(seed, 0.8), fitness(child, 0.7), 0.9)
    assert not decision.admissible
    assert "historical floor" in decision.reason


def test_score_gain_must_pay_for_cost():
    seed = Candidate(make_spec(), {"max_steps": 10})
    child = Candidate(make_spec(), {"max_steps": 11}, parent_ids=(seed.candidate_id,))
    decision = RegularizedSelector().judge(fitness(seed, 0.5), fitness(child, 0.52, 200), 0.5)
    assert not decision.admissible
    assert abs(decision.score_delta - 0.02) < 1e-9


def test_negative_cost_is_rejected_fail_closed():
    seed = Candidate(make_spec(), {"max_steps": 10})
    child = Candidate(make_spec(), {"max_steps": 11}, parent_ids=(seed.candidate_id,))
    decision = RegularizedSelector().judge(fitness(seed, 0.5), fitness(child, 0.6, -1), 0.5)
    assert not decision.admissible
    assert decision.cost_delta == float("inf")
    assert "negative cost" in decision.reason


def test_positive_cost_against_zero_cost_incumbent_is_rejected():
    seed = Candidate(make_spec(), {"max_steps": 10})
    child = Candidate(make_spec(), {"max_steps": 11}, parent_ids=(seed.candidate_id,))
    decision = RegularizedSelector().judge(fitness(seed, 0.5, 0), fitness(child, 0.6, 1), 0.5)
    assert not decision.admissible
    assert decision.cost_delta == float("inf")
    assert "zero-cost incumbent" in decision.reason


def test_zero_cost_pair_has_zero_cost_delta():
    seed = Candidate(make_spec(), {"max_steps": 10})
    child = Candidate(make_spec(), {"max_steps": 11}, parent_ids=(seed.candidate_id,))
    decision = RegularizedSelector().judge(fitness(seed, 0.5, 0), fitness(child, 0.52, 0), 0.5)
    assert decision.admissible
    assert decision.cost_delta == 0.0


def test_zero_cost_candidate_is_a_full_cost_reduction():
    seed = Candidate(make_spec(), {"max_steps": 10})
    child = Candidate(make_spec(), {"max_steps": 11}, parent_ids=(seed.candidate_id,))
    decision = RegularizedSelector().judge(fitness(seed, 0.5, 100), fitness(child, 0.5, 0), 0.5)
    assert decision.admissible
    assert decision.cost_delta == -1.0


def test_novelty_can_make_a_within_band_candidate_admissible():
    seed = Candidate(make_spec(), {"max_steps": 10})
    child = Candidate(make_spec(), {"max_steps": 11}, parent_ids=(seed.candidate_id,))
    decision = RegularizedSelector(
        SelectionPolicy(score_weight=0, cost_weight=15, novelty_weight=1)
    ).judge(
        fitness(seed, 0.5, 100),
        fitness(child, 0.505, 100),
        0.5,
        candidate_components=("skill",),
        tried_components=(),
    )
    assert decision.admissible
    assert structural_novelty(("skill", "prompt"), ("prompt",)) == 0.5


def test_select_returns_best_admissible_candidate():
    seed = Candidate(make_spec(), {"max_steps": 10})
    first = Candidate(make_spec(), {"max_steps": 11}, parent_ids=(seed.candidate_id,))
    second = Candidate(make_spec(), {"max_steps": 12}, parent_ids=(seed.candidate_id,))
    winner, decisions = RegularizedSelector().select(
        fitness(seed, 0.5),
        [fitness(first, 0.6), fitness(second, 0.55)],
        0.5,
    )
    assert winner is not None
    assert winner.candidate is first
    assert len(decisions) == 2
