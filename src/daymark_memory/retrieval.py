"""Optional local semantic ranking over a host-authorized catalog."""

import math


def fuse(*rankings):
    """Reciprocal rank fusion. Ties retain the first ranking's order."""
    scores = {}
    for ranking in rankings:
        for rank, name in enumerate(ranking, 1):
            scores[name] = scores.get(name, 0.0) + 1 / (60 + rank)
    return sorted(scores, key=scores.get, reverse=True)


def _unit(vector):
    row = [float(x) for x in vector]
    norm = math.hypot(*row)
    if not norm or not math.isfinite(norm):
        raise ValueError("invalid embedding")
    return [x / norm for x in row]


def semantic(query, labels, encoder, min_cosine):
    """Score labels only. The local encoder must preserve order and dimension."""
    vectors = list(encoder([query, *labels.values()]))
    if len(vectors) != len(labels) + 1:
        raise ValueError("embedding count mismatch")
    needle = _unit(vectors[0])
    scores = {}
    for name, vector in zip(labels, vectors[1:], strict=True):
        scores[name] = math.fsum(x * y for x, y in zip(needle, _unit(vector), strict=True))
    # Relative window and absolute floor from the lab's query/query E5 calibration.
    cutoff = max(min_cosine, max(scores.values()) - 0.035)
    return [k for k in sorted(scores, key=scores.get, reverse=True) if scores[k] >= cutoff][:3]
