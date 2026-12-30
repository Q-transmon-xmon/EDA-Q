"""Exact minimax V2 selector with lazy CAD and bitset triangle searches."""

import numpy as np


def first_triangle(adj, allowed=None):
    n = len(adj)
    allowed = (1 << n) - 1 if allowed is None else allowed
    for i in range(n):
        if not ((allowed >> i) & 1):
            continue
        neighbors = adj[i] & allowed & ~((1 << (i + 1)) - 1)
        while neighbors:
            bit = neighbors & -neighbors
            j = bit.bit_length() - 1
            common = adj[j] & neighbors & ~((1 << (j + 1)) - 1)
            if common:
                return (i, j, (common & -common).bit_length() - 1)
            neighbors ^= bit
    return None


def select(u, x, pred, target, excluded, cad_check, status=None):
    n = len(u)
    r, coupling = residuals(pred, target)
    status = np.full(n, -1, int) if status is None else status
    valid = np.isfinite(u).all(1) & ((u > 0) & (u < 1)).all(1) & ~excluded & np.isfinite(r)
    order = sorted(np.flatnonzero(valid), key=lambda i: (r[i], i))
    ids: list[int] = []
    adj: list[int] = []
    threshold = None
    # The first residual level containing a legal triangle is globally minimax.
    for candidate in order:
        if threshold is not None and r[candidate] > threshold:
            break
        if status[candidate] == -1:
            status[candidate] = cad_check(x[candidate])
        if status[candidate] != 1:
            continue
        k = len(ids)
        edges = g1_rows(u[candidate], u[ids])[0] if ids else np.array([], bool)
        bits = 0
        for j in np.flatnonzero(edges):
            bits |= 1 << int(j)
            adj[j] |= 1 << k
        adj.append(bits)
        ids.append(int(candidate))
        # Any new triangle must include this vertex.
        neighbors = bits
        while neighbors:
            bit = neighbors & -neighbors
            j = bit.bit_length() - 1
            if adj[j] & bits:
                threshold = float(r[candidate])
                break
            neighbors ^= bit
    if threshold is None:
        return dict(
            indices=[],
            kind="reject_no_legal_G1_triangle",
            predicted_primary_pass=False,
            max_primary_residual=None,
            D3=0.0,
            CAD_checked=int((status != -1).sum()),
        )
    # Sort by original index before resolving supplementary, distance and lexicographic ties.
    idx = np.argsort(ids)
    ordered = np.array(ids)[idx]
    m = len(ordered)
    graph, length = [], np.zeros((m, m), float)
    for i in range(m):
        edges, lens = g1_rows(u[ordered[i]], u[ordered])
        edges[i] = False
        length[i] = lens
        graph.append(sum(1 << int(j) for j in np.flatnonzero(edges)))
    allowed = (1 << m) - 1
    supplemental = sum(1 << i for i, original in enumerate(ordered) if coupling[original])
    if first_triangle(graph, supplemental) is not None:
        allowed = supplemental
    # Maximize shortest edge by monotone graph pruning, without enumerating triples.
    edgevalues = np.unique(
        length[np.array([[bool((row >> j) & 1) for j in range(m)] for row in graph])]
    )
    lo, hi, best = 0, len(edgevalues) - 1, 0

    def pruned(cut):
        return [
            row & sum(1 << int(j) for j in np.flatnonzero(length[i] >= cut))
            for i, row in enumerate(graph)
        ]

    while lo <= hi:
        mid = (lo + hi) // 2
        if first_triangle(pruned(edgevalues[mid]), allowed) is not None:
            best, lo = mid, mid + 1
        else:
            hi = mid - 1
    triple = first_triangle(pruned(edgevalues[best]), allowed)
    selected = ordered[list(triple)].tolist()
    return dict(
        indices=selected,
        kind="predicted_primary_G1" if threshold <= 1 else "fallback_no_predicted_triangle",
        predicted_primary_pass=threshold <= 1,
        max_primary_residual=threshold,
        supplementary10_pass=bool(coupling[selected].all()),
        D3=float(edgevalues[best]),
        CAD_checked=int((status != -1).sum()),
    )


def residuals(pred, target):
    target = np.asarray(target, float)
    if (
        target.shape != (7,)
        or not np.isfinite(target).all()
        or (target[:2] <= 0).any()
        or (target[2:4] == 0).any()
    ):
        raise ValueError("Invalid primary denominators")
    p = np.asarray(pred, float)
    r = np.max(abs(p[:, :4] - target[:4]) / (abs(target[:4]) * [0.02, 0.02, 0.05, 0.05]), axis=1)
    r[~np.isfinite(p).all(1)] = np.inf
    coupling = (abs(p[:, 4:] - target[4:]) <= np.maximum(0.10 * abs(target[4:]), 1.0)).all(1)
    return r, coupling


def g1_rows(u, v):
    delta = abs(np.asarray(v) - np.asarray(u))
    sq = delta * delta
    total = sq.sum(axis=-1)
    length = np.sqrt(total)
    blocks = (delta.reshape(-1, 3, 3).max(-1) >= 0.10).sum(-1)
    concentration = np.sort(sq, axis=-1)[:, -2:].sum(-1)
    return (
        (length >= 0.35)
        & ((delta >= 0.10).sum(-1) >= 4)
        & (blocks >= 2)
        & (concentration <= 0.75 * total)
    ), length


def exclusions(x, train, anchors=()):
    forbidden = {np.asarray(v, np.float64).tobytes() for v in list(train) + list(anchors)}
    excluded = []
    for row in x:
        key = np.asarray(row, np.float64).tobytes()
        excluded.append(key in forbidden)
        forbidden.add(key)
    return np.array(excluded, bool)
