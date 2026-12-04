"""Select deterministic duration-balanced pytest shards."""

import json
import os
import statistics
from collections import defaultdict
from pathlib import Path

import pytest
from shard_plan import MAX_ATOMIC_GROUP_SECONDS, partition_nodeids


DURATIONS = Path(__file__).with_name("test_durations.json")


def _item_data(items: list[pytest.Item], suite_id: str) -> list[dict[str, str | float]]:
    suite = json.loads(DURATIONS.read_text(encoding="utf-8"))["suites"].get(
        suite_id, {}
    )
    class_data = suite.get("classes", {})
    class_weights = [
        value["seconds"] / max(1, value["tests"]) for value in class_data.values()
    ]
    default_weight = statistics.median(class_weights) if class_weights else 1.0
    result = []
    for item in items:
        module, *parts = item.nodeid.split("::")
        module = module.split("@", 1)[0]
        class_name = module.removesuffix(".py").replace("/", ".")
        if parts and not parts[0].startswith("test_"):
            class_name += f"::{parts[0]}"
        class_duration = class_data.get(class_name, {})
        test_count = max(1, class_duration.get("tests", 1))
        weight = class_duration.get("seconds", default_weight * test_count) / test_count
        group_marks = tuple(
            sorted(
                str(mark.args[0])
                if mark.args
                else str(mark.kwargs.get("name", "default"))
                for mark in item.iter_markers("xdist_group")
            )
        )
        if group_marks:
            group = "group:" + "_".join(group_marks)
        elif parts and not parts[0].startswith("test_"):
            group = class_name
        else:
            group = module
        result.append(
            {
                "nodeid": item.nodeid,
                "group": group,
                "scope": class_name
                if parts and not parts[0].startswith("test_")
                else module,
                "seconds": weight,
            }
        )
    totals: dict[str, float] = defaultdict(float)
    for item in result:
        group = str(item["group"])
        totals[group] += float(item["seconds"])
    for item in result:
        group = str(item["group"])
        if group.startswith("group:") and totals[group] > MAX_ATOMIC_GROUP_SECONDS:
            item["group"] = f"{group}:{item['scope']}"
    totals.clear()
    for item in result:
        totals[str(item["group"])] += float(item["seconds"])
    for item in result:
        group = str(item["group"])
        if totals[group] > MAX_ATOMIC_GROUP_SECONDS:
            # Per-job stores isolate shards; marks still serialize tests on each worker.
            item["group"] = f"node:{item['nodeid']}"
    return result


@pytest.hookimpl(trylast=True)
def pytest_collection_modifyitems(
    session: pytest.Session, config: pytest.Config, items: list[pytest.Item]
) -> None:
    """Apply configured shard selection after pytest has applied test filters."""
    suite_id = os.environ.get("AGRAG_TEST_SUITE_ID")
    if not suite_id:
        return
    data = _item_data(items, suite_id)
    report_path = os.environ.get("AGRAG_SHARD_REPORT")
    if report_path:
        Path(report_path).write_text(json.dumps(data), encoding="utf-8")
    shard_value = os.environ.get("AGRAG_TEST_SHARD")
    if not shard_value:
        return
    selected_suite, shard = shard_value.split(":", 1)
    if selected_suite != suite_id:
        raise pytest.UsageError("Shard suite ID does not match the selected suite")
    shard_index, shard_count = map(int, shard.split("/", 1))
    selected = set(partition_nodeids(data, shard_count)[shard_index])
    deselected = [item for item in items if item.nodeid not in selected]
    items[:] = [item for item in items if item.nodeid in selected]
    config.hook.pytest_deselected(items=deselected)
