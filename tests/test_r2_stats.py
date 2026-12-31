import pytest

from loom_evolve.experiment_stats import cluster_sensitivity, paired_bootstrap


def test_paired_bootstrap_is_deterministic():
    a=[1,1,0,1];b=[1,0,0,0]
    assert paired_bootstrap(a,b)==paired_bootstrap(a,b)
    assert paired_bootstrap(a,b)['difference']==.5

def test_bootstrap_rejects_unpaired_samples():
    with pytest.raises(ValueError): paired_bootstrap([1],[0,1])


def test_cluster_sensitivity_flags_direction_flip_as_uncertain():
    left = [1, 1, 1, 1, 0, 0]
    right = [0, 0, 0, 0, 1, 1]
    labels = ["extraction"] * 4 + ["code_repair"] * 2
    result = cluster_sensitivity(left, right, labels, iterations=200)
    assert result["pooled_difference"] == pytest.approx(1 / 3)
    assert result["clusters"]["extraction"]["difference"] == 1.0
    assert result["clusters"]["extraction"]["runs"] == 4
    assert result["clusters"]["code_repair"]["difference"] == -1.0
    assert result["clusters"]["code_repair"]["runs"] == 2
    assert result["flipped_clusters"] == ["code_repair"]
    assert result["verdict"] == "uncertain"
    assert result == cluster_sensitivity(left, right, labels, iterations=200)


def test_cluster_sensitivity_reports_consistent_strata():
    result = cluster_sensitivity([1, 1, 0, 0], [0, 0, 0, 0],
                                 ["extraction", "extraction", "tool_workflow", "tool_workflow"],
                                 iterations=200)
    assert result["flipped_clusters"] == []
    assert result["verdict"] == "consistent"
    assert result["clusters"]["tool_workflow"]["difference"] == 0.0


def test_cluster_sensitivity_rejects_unaligned_input():
    with pytest.raises(ValueError):
        cluster_sensitivity([1, 0], [0, 0], ["extraction"], iterations=200)
    with pytest.raises(ValueError):
        cluster_sensitivity([1], [0, 1], ["extraction", "extraction"], iterations=200)
