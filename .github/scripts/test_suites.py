"""List and run the integration suites used by CI."""

import argparse
import json
import os
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path

from shard_plan import MAX_ATOMIC_GROUP_SECONDS, partition_nodeids


INVENTORY = Path(__file__).with_name("test_suites.json")
DURATIONS = Path(__file__).with_name("test_durations.json")
SHARD_TARGET_SECONDS = 180
SHARD_SETUP_ALLOWANCE_SECONDS = 120


def main() -> None:
    """Run a named suite or print the CI matrix."""
    parser = argparse.ArgumentParser()
    parser.add_argument("--shard", help="Run shard INDEX/COUNT of one suite")
    parser.add_argument("--verify-shards", action="store_true")
    parser.add_argument("--matrix", choices=("integration", "e2e", "pr"))
    parser.add_argument(
        "--selection",
        help="JSON object of selector outputs; omit it to print the group unchanged",
    )
    parser.add_argument("suite", nargs="?", help="Suite ID, or 'all'")
    parser.add_argument("--junit-dir", type=Path)
    raw_args = sys.argv[1:]
    separator = raw_args.index("--") if "--" in raw_args else len(raw_args)
    pytest_args = raw_args[separator + 1 :] if separator < len(raw_args) else []
    args = parser.parse_args(raw_args[:separator])
    inventory = json.loads(INVENTORY.read_text(encoding="utf-8"))
    all_suites = [suite for group in inventory.values() for suite in group]
    ids = [suite["id"] for suite in all_suites]
    if len(ids) != len(set(ids)):
        parser.error("Duplicate suite IDs in test_suites.json")
    if args.matrix:
        if args.selection is None:
            entries = [_matrix_entry(suite) for suite in inventory[args.matrix]]
        else:
            entries = select_matrix(
                inventory, args.matrix, json.loads(args.selection), load_durations()
            )
        print(json.dumps({"include": entries}))
        return

    if args.verify_shards:
        selected = (
            inventory[args.suite]
            if args.suite in inventory
            else [suite for suite in all_suites if suite["id"] == args.suite]
            if args.suite
            else inventory["integration"] + inventory["e2e"]
        )
        if not selected:
            parser.error(f"Unknown suite: {args.suite}")
        verify_shards(selected, pytest_args)
        return
    if not args.suite:
        for suite in all_suites:
            print(suite["id"])
        return
    selected = (
        inventory[args.suite]
        if args.suite in inventory
        else [
            suite
            for suite in all_suites
            if (
                args.suite == "all"
                and suite not in inventory["regression"]
                and not suite["id"].startswith("pr-")
            )
            or args.suite == suite["id"]
        ]
    )
    if not selected:
        parser.error(f"Unknown suite: {args.suite}")
    if args.shard and len(selected) != 1:
        parser.error("--shard requires one suite ID")
    for suite in selected:
        run_suite(suite, pytest_args, args.junit_dir, args.shard)


MATRIX_KEYS = ("id", "suite_id", "backend", "services", "timeout", "shard", "shards")


def select_matrix(
    inventory: dict, matrix: str, selection: dict[str, str], durations: dict
) -> list[dict]:
    """Return the GitHub matrix entries for one job group and selector outputs.

    A lane whose selector output is missing or not "false" runs, so an absent
    output from a changed selector fails open to the full lane. A regression
    suite marked with ``skipped_when_lane`` is dropped when that lane runs,
    because the full lane selects the same cases.
    """
    if matrix == "pr":
        return [_matrix_entry(suite) for suite in inventory["pr"]]
    suites = [suite for suite in inventory[matrix] if _lane_selected(suite, selection)]
    regression = [
        suite
        for suite in inventory["regression"]
        if matrix == "integration"
        and _lane_selected(suite, selection)
        and not _runs_full_lane(suite, selection)
    ]
    expanded = expand_shards(suites, durations) + regression
    return [_matrix_entry(suite) for suite in expanded]


def _lane_selected(suite: dict, selection: dict[str, str]) -> bool:
    return selection.get(f"lane_{suite['lane']}", "true") != "false"


def _runs_full_lane(suite: dict, selection: dict[str, str]) -> bool:
    lane = suite.get("skipped_when_lane")
    return lane is not None and selection.get(f"lane_{lane}", "true") != "false"


def _matrix_entry(suite: dict) -> dict:
    return {key: suite[key] for key in MATRIX_KEYS if key in suite}


def load_durations() -> dict:
    """Load measured test durations and suite wall times."""
    return json.loads(DURATIONS.read_text(encoding="utf-8"))


def expand_shards(group: list[dict], durations: dict) -> list[dict]:
    """Expand configured suites into stable shards using prior CI durations."""
    expanded = []
    for suite in group:
        wall_seconds = durations["suite_wall_seconds"].get(suite["id"])
        if wall_seconds is None:
            class_durations = (
                durations["suites"].get(suite["id"], {}).get("classes", {})
            )
            wall_seconds = (
                sum(value["seconds"] for value in class_durations.values())
                / max(1, suite["workers"])
                + SHARD_SETUP_ALLOWANCE_SECONDS
            )
        execution_seconds = max(0, wall_seconds - SHARD_SETUP_ALLOWANCE_SECONDS)
        count = max(
            1,
            int((execution_seconds + SHARD_TARGET_SECONDS - 1) // SHARD_TARGET_SECONDS),
        )
        for shard in range(count):
            expanded.append(
                {
                    **suite,
                    "suite_id": suite["id"],
                    "id": f"{suite['id']}-shard-{shard}",
                    "shard": shard,
                    "shards": count,
                }
            )
    return expanded


def run_suite(
    suite: dict,
    pytest_args: list[str],
    junit_dir: Path | None,
    shard: str | None = None,
) -> None:
    """Run one suite with its configured backend and optional shard selection."""
    env = suite_environment(suite)
    if shard:
        shard_index, shard_count = parse_shard(shard)
        env["AGRAG_TEST_SHARD"] = f"{suite['id']}:{shard_index}/{shard_count}"
    command = suite_command(suite, pytest_args)
    if junit_dir:
        junit_dir.mkdir(parents=True, exist_ok=True)
        command.append(f"--junitxml={junit_dir / (suite['id'] + '.xml')}")
    print(f"Running {suite['id']}", flush=True)
    result = subprocess.run(command, env=env, check=False)
    if result.returncode:
        sys.exit(result.returncode)


def parse_shard(shard: str) -> tuple[int, int]:
    """Parse and validate a zero-based shard index and count."""
    try:
        index_text, count_text = shard.split("/", 1)
        index, count = int(index_text), int(count_text)
    except ValueError as error:
        raise SystemExit("--shard must use INDEX/COUNT format") from error
    if count < 1 or not 0 <= index < count:
        raise SystemExit("--shard index must be between zero and COUNT - 1")
    return index, count


def suite_environment(suite: dict) -> dict[str, str]:
    """Return the isolated test environment for one backend configuration."""
    prefixes = (
        "LLM_",
        "AGENT_LLM_",
        "EXTRACTION_LLM_",
        "EVAL_JUDGE_",
        "OPENAI_",
        "ANTHROPIC_",
        "AZURE_OPENAI_",
        "GEMINI_",
    )
    env = {
        key: value for key, value in os.environ.items() if not key.startswith(prefixes)
    }
    env.pop("GOOGLE_API_KEY", None)
    env["DEEPEVAL_DISABLE_DOTENV"] = "1"
    env["PYTHON_DOTENV_DISABLED"] = "1"
    if env.get("COVERAGE_FILE"):
        env["COVERAGE_FILE"] = str(Path(env["COVERAGE_FILE"]).resolve())
    env.pop("AGRAG_TEST_SHARD", None)
    env.pop("AGRAG_SHARD_REPORT", None)
    env["AGRAG_TEST_BACKENDS"] = suite["backend"]
    env["AGRAG_TEST_SUITE_ID"] = suite["id"]
    env["AGRAG_TEST_VECTOR_STORES"] = suite.get("vector_store", "fake")
    scripts_path = str(Path(__file__).resolve().parent)
    env["PYTHONPATH"] = os.pathsep.join(
        path for path in (scripts_path, env.get("PYTHONPATH", "")) if path
    )
    if suite.get("reuse_neo4j"):
        env["AGRAG_TEST_REUSE_NEO4J"] = "1"
    else:
        env.pop("AGRAG_TEST_REUSE_NEO4J", None)
    return {
        **{
            "QDRANT_URL": "http://localhost:7961",
            "QDRANT_COLLECTION_PREFIX": "ci_qdrant",
            "MILVUS_URI": "http://localhost:7971",
            "MILVUS_COLLECTION_PREFIX": "ci_milvus",
            "WEAVIATE_MODE": "custom",
            "WEAVIATE_URL": "http://localhost:8080",
            "WEAVIATE_GRPC_PORT": "50051",
            "WEAVIATE_API_KEY": "ci-weaviate-key",
            "WEAVIATE_COLLECTION_PREFIX": "ci_weaviate",
        },
        **env,
    }


def suite_command(suite: dict, pytest_args: list[str]) -> list[str]:
    """Build the existing pytest command for one suite."""
    return [
        sys.executable,
        "-m",
        "pytest",
        "-p",
        "no:deepeval",
        "-p",
        "pytest_shards",
        *shlex.split(suite["paths"]),
        "-v",
        "-n",
        str(suite["workers"]),
        "--dist",
        suite["dist"],
        "-o",
        "addopts=--strict-markers --strict-config --disable-socket "
        "--allow-unix-socket -ra",
        *pytest_args,
    ]


def verify_shards(suites: list[dict], pytest_args: list[str]) -> None:
    """Collect exact pytest IDs and confirm shard assignments are disjoint."""
    durations = load_durations()
    total_nodeids = 0
    for suite in suites:
        expanded = expand_shards([suite], durations)
        shard_count = expanded[0]["shards"]
        with tempfile.TemporaryDirectory() as report_directory:
            report_path = Path(report_directory) / "collected-nodeids.json"
            env = suite_environment(suite)
            env["AGRAG_SHARD_REPORT"] = str(report_path)
            command = suite_command(suite, [*pytest_args, "--collect-only", "-q"])
            command[command.index("-n") + 1] = "0"
            result = subprocess.run(
                command,
                env=env,
                check=False,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                text=True,
            )
            if result.returncode:
                print(result.stderr, file=sys.stderr)
                raise SystemExit(result.returncode)
            items = json.loads(report_path.read_text(encoding="utf-8"))
        partitions = partition_nodeids(items, shard_count)
        combined = [nodeid for partition in partitions for nodeid in partition]
        nodeids = {item["nodeid"] for item in items}
        if len(combined) != len(set(combined)) or set(combined) != nodeids:
            raise SystemExit(f"Shard partition failed for {suite['id']}")
        empty = sum(not partition for partition in partitions)
        if empty:
            raise SystemExit(f"{suite['id']}: {empty} shards have no selected tests")
        total_nodeids += len(nodeids)
        print(f"{suite['id']}: {len(nodeids)} node IDs across {shard_count} shards")
        group_durations: dict[str, float] = {}
        for item in items:
            group = str(item["group"])
            if group.startswith("group:"):
                group_durations[group] = group_durations.get(group, 0) + float(
                    item["seconds"]
                )
        oversized_groups = [
            (group, seconds)
            for group, seconds in group_durations.items()
            if seconds > MAX_ATOMIC_GROUP_SECONDS
        ]
        if oversized_groups:
            details = ", ".join(
                f"{group.removeprefix('group:')} ({seconds:.0f}s)"
                for group, seconds in sorted(
                    oversized_groups, key=lambda value: -value[1]
                )
            )
            print(f"  retained xdist_group affinities above 180s: {details}")
    print(f"Total pytest node IDs checked: {total_nodeids}")


if __name__ == "__main__":
    main()
