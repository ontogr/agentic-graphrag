"""Check that CI matrices follow the selector lanes and keep regression cases."""

import importlib.util
import json
import sys
from pathlib import Path

import pytest


_SCRIPTS = Path(__file__).parents[2] / ".github" / "scripts"
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, _SCRIPTS / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


test_suites = _load("test_suites")
ci_changes = _load("ci_changes")


def _inventory() -> dict:
    return json.loads(test_suites.INVENTORY.read_text(encoding="utf-8"))


def _ids(matrix: list[dict]) -> set[str]:
    return {entry["id"] for entry in matrix}


def _matrix(group: str, selection: dict[str, str]) -> list[dict]:
    return test_suites.select_matrix(
        _inventory(), group, selection, test_suites.load_durations()
    )


def _selection(paths: list[str], *, force_all: bool = False) -> dict[str, str]:
    """Return selector outputs as the workflow passes them: "true" or "false"."""
    selected = ci_changes.classify(paths, force_all=force_all)
    return {key: "true" if value else "false" for key, value in selected.items()}


def _cli_matrix(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    group: str,
    selection: dict[str, str] | None = None,
) -> list[dict]:
    """Run the matrix command the way the integration workflow does."""
    argv = ["test_suites.py", "--matrix", group]
    if selection is not None:
        argv += ["--selection", json.dumps(selection)]
    monkeypatch.setattr(sys, "argv", argv)
    test_suites.main()
    return json.loads(capsys.readouterr().out)["include"]


def test_every_suite_lane_is_known_to_the_selector() -> None:
    """A suite lane must be one the selector emits, or it cannot be selected."""
    inventory = _inventory()
    suites = inventory["integration"] + inventory["e2e"] + inventory["regression"]

    lanes = {suite["lane"] for suite in suites}

    assert lanes <= set(ci_changes.LANES)


def test_suite_ids_are_unique_across_groups() -> None:
    """Every suite ID is unique, so each matrix entry has one owner."""
    ids = [suite["id"] for group in _inventory().values() for suite in group]

    assert len(ids) == len(set(ids))


@pytest.mark.parametrize(
    "selection", [{}, {"lane_neo4j_evidence": ""}], ids=["absent", "blank"]
)
def test_missing_selector_outputs_select_every_lane(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    selection: dict[str, str],
) -> None:
    """Absent or blank outputs from a first pull request fail open to every lane."""
    ids = _ids(_cli_matrix(monkeypatch, capsys, "integration", selection))

    assert "falkordb-graph-store-shard-0" in ids
    assert "neo4j-evidence-graph-shard-0" in ids
    assert "neo4j-vector-milvus-shard-0" in ids
    # The full FalkorDB lane runs, so it covers the FalkorDB regression copies.
    assert "regression-falkordb-graph" not in ids


def test_ordinary_pull_request_runs_falkordb_evidence_graph_as_primary(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """An unrelated change runs one FalkorDB evidence shard and no Neo4j copies."""
    selection = _selection(["agrag/ingestion/cutover.py"])

    ids = _ids(_cli_matrix(monkeypatch, capsys, "integration", selection))

    assert "falkordb-evidence-graph-shard-0" in ids
    assert not any(item.startswith("neo4j-evidence-graph-") for item in ids)
    assert "neo4j-evidence-search-shard-0" in ids


@pytest.mark.parametrize(
    "path",
    [
        "agrag/graphdb/neo4j.py",
        "agrag/cypher/entities.py",
        "agrag/evidence/search.py",
        "agrag/retrieval/filters.py",
        "agrag/common/project_settings.py",
        "docker/docker-compose.ci.yml",
        "tests/integration/retrieval/evidence/test_fetch.py",
    ],
)
def test_neo4j_evidence_graph_expands_on_relevant_paths(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], path: str
) -> None:
    """Graph store, evidence, retrieval, and shared paths also run the Neo4j copy."""
    selection = _selection([path])

    ids = _ids(_cli_matrix(monkeypatch, capsys, "integration", selection))

    assert "neo4j-evidence-graph-shard-0" in ids
    assert "falkordb-evidence-graph-shard-0" in ids


@pytest.mark.parametrize(
    ("paths", "force_all"),
    [([], True), (["unknown-root/new_file.txt"], False)],
    ids=["scheduled", "unclassifiable"],
)
def test_full_and_unclassifiable_runs_select_every_integration_suite(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    paths: list[str],
    force_all: bool,
) -> None:
    """Scheduled, manual, and unknown-path runs keep every integration suite."""
    selection = _selection(paths, force_all=force_all)

    ids = _ids(_cli_matrix(monkeypatch, capsys, "integration", selection))

    for suite in _inventory()["integration"]:
        assert f"{suite['id']}-shard-0" in ids


def test_push_runs_the_pr_smoke_rows_unchanged(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Pushes run the fixed PR group with no shard expansion."""
    matrix = _cli_matrix(monkeypatch, capsys, "pr")

    assert _ids(matrix) == {suite["id"] for suite in _inventory()["pr"]}
    assert not any("shard" in entry for entry in matrix)


def test_regression_cases_run_once_per_lane(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A regression case is dropped only when the full lane that covers it runs."""
    regression = {suite["id"]: suite for suite in _inventory()["regression"]}
    full_lane_ids = _ids(
        _cli_matrix(
            monkeypatch,
            capsys,
            "integration",
            _selection(["agrag/llm/client.py"], force_all=True),
        )
    )
    narrowed_ids = _ids(
        _cli_matrix(
            monkeypatch,
            capsys,
            "integration",
            {"lane_falkordb": "false"},
        )
    )

    covered_by_full_lane = {
        suite_id
        for suite_id, suite in regression.items()
        if "skipped_when_lane" in suite
    }
    assert full_lane_ids & set(regression) == set(regression) - covered_by_full_lane
    assert narrowed_ids & set(regression) == set(regression)


def test_disabled_falkordb_lane_keeps_falkordb_regression_cases(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Ordinary changes drop the full FalkorDB shards but keep the narrow set."""
    ids = _ids(
        _cli_matrix(monkeypatch, capsys, "integration", {"lane_falkordb": "false"})
    )

    assert not any(item.startswith("falkordb-graph-store") for item in ids)
    assert "regression-falkordb-graph" in ids
    assert "neo4j-graphdb-shard-0" in ids


def test_smoke_selection_drops_primary_and_relate_suites() -> None:
    """Smoke selection drops primary and relate suites.

    The full FalkorDB lane still runs, so it covers the FalkorDB regression
    copies.
    """
    selection = {"lane_primary": "false", "lane_relate": "false"}
    ids = _ids(_matrix("integration", selection))

    assert "regression-falkordb-graph" not in ids
    assert not any(item.startswith("neo4j-graphdb") for item in ids)
    assert "relate-graphdb" not in ids
    assert "falkordb-evidence-graph-shard-0" not in ids
    assert _matrix("e2e", selection) == []
