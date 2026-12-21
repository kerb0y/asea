"""Paired statistics for the ASEA ablation protocol. Standard library only.

Primary comparisons use paired differences on the same instances, bootstrap
confidence intervals, exact McNemar for binary resolved outcomes, Wilcoxon
signed-rank for cost and time, and Holm correction within the primary family.
"""
import math
import random
import statistics
from collections import Counter


def paired_bootstrap_diff(a, b, resamples=10000, seed=20261221, alpha=0.05):
    """Bootstrap CI for mean(a - b) over paired observations."""
    if len(a) != len(b) or not a:
        raise ValueError("paired samples must be non-empty and equal length")
    diffs = [x - y for x, y in zip(a, b)]
    observed = statistics.mean(diffs)
    rng = random.Random(seed)
    n = len(diffs)
    means = []
    for _ in range(resamples):
        means.append(statistics.mean(diffs[rng.randrange(n)] for _ in range(n)))
    means.sort()
    lo = means[int((alpha / 2) * resamples)]
    hi = means[min(resamples - 1, int((1 - alpha / 2) * resamples))]
    # Two-sided bootstrap p-value against zero difference.
    below = sum(1 for m in means if m <= 0)
    above = sum(1 for m in means if m >= 0)
    p_value = min(1.0, 2 * min(below, above) / resamples)
    return {"n": n, "mean_diff": observed, "ci_low": lo, "ci_high": hi,
            "p_value": p_value, "resamples": resamples, "seed": seed}


def mcnemar_exact(a, b):
    """Exact McNemar test for paired binary outcomes a and b."""
    if len(a) != len(b) or not a:
        raise ValueError("paired samples must be non-empty and equal length")
    discordant_a = sum(1 for x, y in zip(a, b) if x and not y)
    discordant_b = sum(1 for x, y in zip(a, b) if y and not x)
    n = discordant_a + discordant_b
    if n == 0:
        return {"discordant_a_only": 0, "discordant_b_only": 0, "p_value": 1.0}
    k = min(discordant_a, discordant_b)
    tail = sum(math.comb(n, i) for i in range(k + 1)) / (2 ** n)
    return {"discordant_a_only": discordant_a, "discordant_b_only": discordant_b,
            "p_value": min(1.0, 2 * tail)}


def wilcoxon_signed_rank(a, b):
    """Wilcoxon signed-rank test, normal approximation with tie correction."""
    if len(a) != len(b) or not a:
        raise ValueError("paired samples must be non-empty and equal length")
    diffs = [x - y for x, y in zip(a, b) if x != y]
    n = len(diffs)
    if n == 0:
        return {"n_nonzero": 0, "w_plus": 0.0, "z": 0.0, "p_value": 1.0}
    ranked = sorted((abs(d), d) for d in diffs)
    ranks = {}
    i = 0
    tie_correction = 0.0
    while i < n:
        j = i
        while j + 1 < n and ranked[j + 1][0] == ranked[i][0]:
            j += 1
        average_rank = (i + 1 + j + 1) / 2
        for k in range(i, j + 1):
            ranks[k] = average_rank
        tie_size = j - i + 1
        if tie_size > 1:
            tie_correction += tie_size ** 3 - tie_size
        i = j + 1
    w_plus = sum(ranks[i] for i, (_, d) in enumerate(ranked) if d > 0)
    mean_w = n * (n + 1) / 4
    var_w = n * (n + 1) * (2 * n + 1) / 24 - tie_correction / 48
    if var_w <= 0:
        return {"n_nonzero": n, "w_plus": w_plus, "z": 0.0, "p_value": 1.0}
    z = (w_plus - mean_w) / math.sqrt(var_w)
    p_value = math.erfc(abs(z) / math.sqrt(2))
    return {"n_nonzero": n, "w_plus": w_plus, "z": z, "p_value": p_value}


def holm_adjust(p_values):
    """Holm step-down adjusted p-values, returned in original order."""
    m = len(p_values)
    order = sorted(range(m), key=lambda i: p_values[i])
    adjusted = [0.0] * m
    running_max = 0.0
    for rank, index in enumerate(order):
        value = (m - rank) * p_values[index]
        running_max = max(running_max, value)
        adjusted[index] = min(1.0, running_max)
    return adjusted


def cohen_kappa(labels_a, labels_b):
    if len(labels_a) != len(labels_b) or not labels_a:
        raise ValueError("label lists must be non-empty and equal length")
    n = len(labels_a)
    observed = sum(1 for x, y in zip(labels_a, labels_b) if x == y) / n
    counts_a = Counter(labels_a)
    counts_b = Counter(labels_b)
    expected = sum((counts_a[label] / n) * (counts_b[label] / n)
                   for label in set(counts_a) | set(counts_b))
    if expected == 1:
        return 1.0
    return (observed - expected) / (1 - expected)


def confusion_matrix(predicted, actual):
    """Binary confusion counts. Predicted and actual are truthy/falsy lists."""
    return {
        "true_positive": sum(1 for p, a in zip(predicted, actual) if p and a),
        "false_positive": sum(1 for p, a in zip(predicted, actual) if p and not a),
        "false_negative": sum(1 for p, a in zip(predicted, actual) if not p and a),
        "true_negative": sum(1 for p, a in zip(predicted, actual) if not p and not a),
    }
