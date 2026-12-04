"""Partition collected pytest node IDs without importing test dependencies."""

from collections import defaultdict
from typing import TypedDict


MAX_ATOMIC_GROUP_SECONDS = 180


class ShardItem(TypedDict):
    """A collected test with its fixture scope, affinity, and estimated runtime."""

    nodeid: str
    group: str
    scope: str
    seconds: float


def partition_nodeids(items: list[ShardItem], shard_count: int) -> list[list[str]]:
    """Assign whole pytest groups to the least-loaded shard."""
    groups: dict[str, list[ShardItem]] = defaultdict(list)
    for item in items:
        groups[item["group"]].append(item)
    loads = [0.0] * shard_count
    partitions: list[list[str]] = [[] for _ in range(shard_count)]
    ordered_groups = sorted(
        groups.values(),
        key=lambda group: (
            -sum(item["seconds"] for item in group),
            group[0]["group"],
        ),
    )
    for group in ordered_groups:
        shard = min(range(shard_count), key=lambda index: (loads[index], index))
        for item in group:
            partitions[shard].append(item["nodeid"])
            loads[shard] += item["seconds"]
    return partitions
