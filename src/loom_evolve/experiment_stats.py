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
