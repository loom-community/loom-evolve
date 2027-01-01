import pytest

from loom_evolve.experiment_stats import cluster_bootstrap, cluster_sensitivity, paired_bootstrap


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
    assert result["cluster_bootstrap"] == cluster_bootstrap(
        left, right, labels, iterations=200
    )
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


def test_cluster_bootstrap_resamples_whole_task_clusters_deterministically():
    left = [1, 1, 1, 1, 0, 0]
    right = [0, 0, 0, 0, 1, 1]
    labels = ["extraction"] * 4 + ["code_repair"] * 2

    result = cluster_bootstrap(left, right, labels, iterations=200, seed=7)

    assert result["difference"] == pytest.approx(1 / 3)
    assert result["cluster_count"] == 2
    assert result["cluster_sizes"] == {"extraction": 4, "code_repair": 2}
    assert result["ci95"] == [-1.0, 1.0]
    assert result["method"] == "paired task-cluster percentile bootstrap"
    assert result == cluster_bootstrap(left, right, labels, iterations=200, seed=7)


def test_cluster_bootstrap_preserves_correlated_cluster_uncertainty():
    left = [1, 1, 1, 1, 0, 0, 0, 0]
    right = [0] * 8
    labels = ["extraction"] * 4 + ["code_repair"] * 4

    clustered = cluster_bootstrap(left, right, labels, iterations=200, seed=7)
    independent = paired_bootstrap(left, right, iterations=200, seed=7)

    assert clustered["ci95"] == [0.0, 1.0]
    assert independent["ci95"][0] > clustered["ci95"][0]
    assert independent["ci95"][1] < clustered["ci95"][1]


def test_cluster_bootstrap_rejects_invalid_labels_and_iterations():
    with pytest.raises(ValueError, match="unpaired clusters"):
        cluster_bootstrap([1], [0], [], iterations=10)
    with pytest.raises(ValueError, match="at least 1"):
        cluster_bootstrap([1], [0], ["extraction"], iterations=0)


def test_cluster_bootstrap_rejects_non_finite_scores():
    with pytest.raises(ValueError, match="finite"):
        cluster_bootstrap([1.0, float("nan")], [0.0, 0.0], ["a", "b"], iterations=40)
    with pytest.raises(ValueError, match="finite"):
        cluster_bootstrap([1.0, 0.0], [float("nan"), 0.0], ["a", "b"], iterations=40)
    with pytest.raises(ValueError, match="finite"):
        cluster_bootstrap([float("inf"), 0.0], [0.0, 0.0], ["a", "b"], iterations=40)
    with pytest.raises(ValueError, match="finite"):
        cluster_bootstrap([0.0], [float("-inf")], ["a"], iterations=40)
    with pytest.raises(ValueError, match="finite"):
        cluster_bootstrap([float("inf")], [float("inf")], ["a"], iterations=40)


def test_cluster_sensitivity_rejects_non_finite_scores():
    with pytest.raises(ValueError, match="finite"):
        cluster_sensitivity([1.0, -1.0, float("nan")], [0.0, 0.0, 0.0],
                            ["pos", "neg", "bad"], iterations=40, seed=51)


def test_cluster_bootstrap_small_iterations_use_upper_tail_order_statistic():
    two = cluster_bootstrap([0, 1], [1, 0], ["a", "b"], iterations=2)
    assert two["ci95"] == [-1.0, 0.0]
    three = cluster_bootstrap([0, 1], [1, 0], ["a", "b"], iterations=3)
    assert three["ci95"] == [-1.0, 1.0]
    one = cluster_bootstrap([1], [0], ["a"], iterations=1)
    assert one["ci95"] == [1.0, 1.0]
    assert two["ci95"][0] <= two["ci95"][1]
    assert three["ci95"][0] <= three["ci95"][1]


def test_cluster_bootstrap_is_invariant_to_row_order():
    left = [0, 0, 0, 0, 1, 0]
    right = [1, 0, 0, 0, 0, 0]
    labels = ["a", "a", "a", "b", "c", "c"]
    baseline = cluster_bootstrap(left, right, labels, iterations=200, seed=7)
    perm = [0, 1, 2, 4, 3, 5]
    assert baseline == cluster_bootstrap([left[i] for i in perm], [right[i] for i in perm],
                                         [labels[i] for i in perm], iterations=200, seed=7)
    assert baseline == cluster_bootstrap(left[::-1], right[::-1], labels[::-1],
                                         iterations=200, seed=7)


def test_cluster_sensitivity_verdict_is_invariant_to_row_order():
    left = [1, 1, 1, 1, 0, 0]
    right = [0, 0, 0, 0, 1, 1]
    labels = ["extraction"] * 4 + ["code_repair"] * 2
    perm = [4, 5, 0, 1, 2, 3]
    a = cluster_sensitivity(left, right, labels, iterations=200)
    b = cluster_sensitivity([left[i] for i in perm], [right[i] for i in perm],
                            [labels[i] for i in perm], iterations=200)
    assert a["verdict"] == b["verdict"] == "uncertain"
    assert set(a["flipped_clusters"]) == set(b["flipped_clusters"])
    assert a["cluster_bootstrap"] == b["cluster_bootstrap"]
