"""How sure is a match between a user line and an OSM street? A probability from several signs.

The model of Fellegi and Sunter (1969) as Splink uses it. Every sign (distance, angle, name, class, ...)
is put in a level. A level counts for a match as much as it is more common among true matches (m) than among
other streets close by (u). The signs are added up as if they were independent. m, u and the share of true
matches are learned from the layer itself by expectation maximisation, so a rough layer is not judged like
an accurate one. See NOTICE for Splink. The code here is our own. numpy only, no ArcGIS dependency.
"""
import numpy as np

# sign -> (m, u) per level, best level first: where the learning starts, and what stays when a layer is small
START = {
    "distance": ((0.68, 0.26, 0.04, 0.015, 0.005), (0.05, 0.10, 0.10, 0.15, 0.60)),     # deviations of the drawing: 1, 2, 3, 5
    "angle": ((0.80, 0.17, 0.03), (0.45, 0.30, 0.25)),                      # degrees: 5, 12
    "along": ((0.90, 0.08, 0.02), (0.40, 0.30, 0.30)),                      # share of the line beside the street: 0.95, 0.7
    "name": ((0.90, 0.09, 0.01), (0.10, 0.60, 0.30)),                       # the same, another, that of a street close by
    "class": ((0.70, 0.22, 0.08), (0.35, 0.35, 0.30)),                      # the same, one step apart, more
    "alone": ((0.96, 0.03, 0.01), (0.30, 0.20, 0.50)),                      # no other line, this one is closer, the other is
    "length": ((0.20, 0.25, 0.30, 0.25), (0.05, 0.10, 0.25, 0.60)),         # metres side by side: 200, 80, 25
}
SIGNS = tuple(START)
PRIOR = 0.9
WEIGHT = 200.0      # the starting values count as much as this many pairs


def score(levels, model):
    """Probability of a true match per row. levels: (rows, signs) of level numbers, -1 where a sign is missing."""
    prior, tables = model
    total = np.full(len(levels), np.log(prior) - np.log(1 - prior))
    for k, (m, u) in enumerate(tables):
        seen = levels[:, k] >= 0
        total[seen] += np.log(m[levels[seen, k]] / u[levels[seen, k]])
    return 1 / (1 + np.exp(-np.clip(total, -500, 500)))


def start():
    return PRIOR, [tuple(np.array(v, float) for v in START[s]) for s in SIGNS]


def learn(levels, rounds=50):
    """Learn the model from the pairs, matches and other streets together. Equal rows are counted once."""
    model = start()
    if not len(levels):
        return model
    rows, count = np.unique(levels, axis=0, return_counts=True)
    first = model[1]
    for _ in range(rounds):
        p = score(rows, model)
        tables = []
        for k, (m0, u0) in enumerate(first):
            seen = rows[:, k] >= 0
            new = []
            for share, base in ((p, m0), (1 - p, u0)):
                got = np.bincount(rows[seen, k], (share * count)[seen], len(base)) + WEIGHT * base
                new.append(got / got.sum())
            tables.append(tuple(new))
        prior = float(np.clip((p * count).sum() / count.sum(), 0.01, 0.99))
        done = max(abs(prior - model[0]), max(float(np.abs(a - b).max()) for x, y in zip(tables, model[1])
                                              for a, b in zip(x, y))) < 1e-4
        model = prior, tables
        if done:
            break
    return model
