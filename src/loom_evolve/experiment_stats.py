import random


def paired_bootstrap(left, right, iterations=10000, seed=2026):
    if not left or len(left) != len(right):
        raise ValueError("unpaired samples")
    differences = [a - b for a, b in zip(left, right)]
    rng = random.Random(seed)
    draws = sorted(
        sum(differences[rng.randrange(len(differences))] for _ in differences) / len(differences)
        for _ in range(iterations)
    )
    return {
        "difference": sum(differences) / len(differences),
        "ci95": [draws[int(iterations * 0.025)], draws[int(iterations * 0.975) - 1]],
        "iterations": iterations,
        "seed": seed,
        "method": "paired percentile bootstrap; task clusters sensitivity required",
    }


def cluster_bootstrap(left, right, clusters, iterations=10000, seed=2026):
    """Bootstrap paired differences by resampling complete task clusters.

    Each draw samples the observed clusters with replacement and includes every
    run in each selected cluster. This preserves within-cluster dependence,
    unlike the per-run bootstrap used by :func:`paired_bootstrap`.
    """
    if not left or len(left) != len(right):
        raise ValueError("unpaired samples")
    if len(clusters) != len(left):
        raise ValueError("unpaired clusters")
    if isinstance(iterations, bool) or not isinstance(iterations, int) or iterations < 1:
        raise ValueError("iterations must be at least 1")

    grouped = {}
    for index, label in enumerate(clusters):
        grouped.setdefault(label, []).append(left[index] - right[index])
    labels = list(grouped)
    differences = [difference for values in grouped.values() for difference in values]
    rng = random.Random(seed)
    draws = []
    for _ in range(iterations):
        sampled = [labels[rng.randrange(len(labels))] for _ in labels]
        values = [difference for label in sampled for difference in grouped[label]]
        draws.append(sum(values) / len(values))
    draws.sort()
    return {
        "difference": sum(differences) / len(differences),
        "ci95": [draws[int(iterations * 0.025)], draws[int(iterations * 0.975) - 1]],
        "iterations": iterations,
        "seed": seed,
        "cluster_count": len(labels),
        "cluster_sizes": {label: len(grouped[label]) for label in labels},
        "method": "paired task-cluster percentile bootstrap",
    }


def cluster_sensitivity(left, right, clusters, iterations=10000, seed=2026):
    """Stratified paired recomputation required by the R2 pre-registration (§3).

    ``clusters`` labels each paired run with its task category. A stratum whose
    difference points against the pooled difference makes the verdict
    ``uncertain``; a zero difference carries no direction. ``cluster_bootstrap``
    supplies the separate paired whole-cluster resampling result.
    """
    pooled = paired_bootstrap(left, right, iterations=iterations, seed=seed)["difference"]
    cluster_result = cluster_bootstrap(left, right, clusters, iterations=iterations, seed=seed)
    strata = {}
    for label in dict.fromkeys(clusters):
        indices = [index for index, item in enumerate(clusters) if item == label]
        strata[label] = {
            "runs": len(indices),
            **paired_bootstrap([left[index] for index in indices],
                               [right[index] for index in indices],
                               iterations=iterations, seed=seed),
        }
    flipped = [label for label, item in strata.items()
               if item["difference"] > 0 > pooled or item["difference"] < 0 < pooled]
    return {
        "pooled_difference": pooled,
        "clusters": strata,
        "flipped_clusters": flipped,
        "verdict": "uncertain" if flipped else "consistent",
        "cluster_bootstrap": cluster_result,
        "method": "stratified sensitivity and paired task-cluster bootstrap",
    }
