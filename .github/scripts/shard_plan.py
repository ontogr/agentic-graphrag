"""Partition collected pytest node IDs without importing test dependencies."""

from collections import defaultdict


MAX_ATOMIC_GROUP_SECONDS = 180


def partition_nodeids(
    items: list[dict[str, str | float]], shard_count: int
) -> list[list[str]]:
    """Assign whole pytest groups to the least-loaded shard."""
    groups: dict[str, list[dict[str, str | float]]] = defaultdict(list)
    for item in items:
        groups[str(item["group"])].append(item)
    loads = [0.0] * shard_count
    partitions: list[list[str]] = [[] for _ in range(shard_count)]
    ordered_groups = sorted(
        groups.values(),
        key=lambda group: (
            -sum(float(item["seconds"]) for item in group),
            str(group[0]["group"]),
        ),
    )
    for group in ordered_groups:
        shard = min(range(shard_count), key=lambda index: (loads[index], index))
        for item in group:
            partitions[shard].append(str(item["nodeid"]))
            loads[shard] += float(item["seconds"])
    return partitions
