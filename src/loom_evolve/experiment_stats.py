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


def cluster_sensitivity(left, right, clusters, iterations=10000, seed=2026):
    """Stratified paired recomputation required by the R2 pre-registration (§3).

    ``clusters`` labels each paired run with its task category. A stratum whose
    difference points against the pooled difference makes the verdict
    ``uncertain``; a zero difference carries no direction. This is stratified
    recomputation, not cluster resampling.
    """
    pooled = paired_bootstrap(left, right, iterations=iterations, seed=seed)["difference"]
    if len(clusters) != len(left):
        raise ValueError("unpaired clusters")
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
        "method": "stratified paired percentile bootstrap; cluster resampling not performed",
    }
