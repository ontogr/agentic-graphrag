"""Average-linkage clustering over entity distance matrices."""

from uuid import UUID

import numpy as np


def average_linkage_clusters(
    ids: list[UUID], distances: np.ndarray, *, cut_distance: float
) -> list[list[UUID]]:
    """Group ids into average-linkage clusters cut at a fixed distance.

    Average linkage measures cluster distance as the mean of all member
    pair distances, so one close pair cannot drag distant members into a
    cluster the way single linkage chaining does.

    When merge heights tie, the first pair in row order in the upper triangle
    wins. The merged cluster keeps the lower index. Indices follow input order,
    including when clustering a connected component separately.

    Args:
        ids: Entity identifiers, one per row of ``distances``.
        distances: Square symmetric ``(n, n)`` distance matrix with a zero
            diagonal.
        cut_distance: Inclusive upper bound on merge height.
            Callers pass ``1 - hard_merge_threshold``.

    Returns:
        One id list per cluster, in first-appearance order. Members within
        each cluster follow input order.
    """
    if len(ids) <= 1:
        return [list(ids)] if ids else []

    groups: list[list[int]] = []
    unseen = np.ones(len(ids), dtype=bool)
    for first in range(len(ids)):
        if not unseen[first]:
            continue
        unseen[first] = False
        component = [first]
        # An average at or below the cut requires a pair at or below the cut.
        # Merges therefore stay within connected components of those pairs.
        for member in component:
            neighbors = np.flatnonzero(unseen & (distances[member] <= cut_distance))
            unseen[neighbors] = False
            component.extend(neighbors.tolist())
        if len(component) == 1:
            groups.append(component)
            continue

        component.sort()
        members = [[index] for index in component]
        matrix = distances[np.ix_(component, component)].astype(np.float64, copy=False)
        rows = np.arange(len(component))
        matrix[rows[:, None] >= rows] = np.inf
        sizes = np.ones(len(component), dtype=np.intp)
        nearest = matrix.argmin(axis=1)
        heights = matrix[rows, nearest]

        for _ in range(len(component) - 1):
            left = int(np.argmin(heights))
            if heights[left] > cut_distance:
                break
            right = int(nearest[left])
            merged_size = sizes[left] + sizes[right]
            others = rows[(sizes > 0) & (rows != left) & (rows != right)]
            left_pairs = np.minimum(left, others), np.maximum(left, others)
            right_pairs = np.minimum(right, others), np.maximum(right, others)
            matrix[left_pairs] = (
                sizes[left] * matrix[left_pairs] + sizes[right] * matrix[right_pairs]
            ) / merged_size
            matrix[right, :] = np.inf
            matrix[:, right] = np.inf
            sizes[left] = merged_size
            sizes[right] = 0
            members[left].extend(members[right])
            members[right].clear()

            # Rows that lost their minimum must search again. In other rows only
            # the column for the retained cluster can supply a new minimum.
            heights[right] = np.inf
            stale = rows[
                (sizes > 0) & ((nearest == left) | (nearest == right) | (rows == left))
            ]
            nearest[stale] = matrix[stale].argmin(axis=1)
            heights[stale] = matrix[stale, nearest[stale]]
            updated = matrix[:left, left]
            better = (updated < heights[:left]) | (
                (updated == heights[:left]) & (left < nearest[:left])
            )
            earlier_rows = rows[:left][better]
            nearest[earlier_rows] = left
            heights[earlier_rows] = updated[better]

        groups.extend(sorted(cluster) for cluster in members if cluster)

    groups.sort(key=lambda group: group[0])
    return [[ids[index] for index in group] for group in groups]
