"""Check the CI suite runner's matrix output and failure handling."""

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


def _inventory() -> dict:
    return json.loads(test_suites.INVENTORY.read_text(encoding="utf-8"))


def test_suite_ids_are_unique_across_groups() -> None:
    """Every suite ID is unique, so each matrix entry has one owner."""
    ids = [suite["id"] for group in _inventory().values() for suite in group]

    assert len(ids) == len(set(ids))


@pytest.mark.parametrize("group", ["integration", "e2e"])
def test_full_matrix_selects_every_suite(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], group: str
) -> None:
    """The nightly matrix starts at least one shard of every suite."""
    monkeypatch.setattr(sys, "argv", ["test_suites.py", "--matrix", group])

    test_suites.main()

    ids = {entry["id"] for entry in json.loads(capsys.readouterr().out)["include"]}
    assert {f"{suite['id']}-shard-0" for suite in _inventory()[group]} <= ids


@pytest.mark.parametrize(
    ("keep_going", "expected_ids"),
    [(True, ["a", "b", "c"]), (False, ["a"])],
)
def test_failing_suite_stops_the_run_unless_keep_going(
    keep_going: bool, expected_ids: list[str]
) -> None:
    """A failed suite exits non-zero, and keep_going still runs the rest."""
    started: list[str] = []

    def fake_run(suite: dict) -> int:
        started.append(suite["id"])
        return 1 if suite["id"] == "a" else 0

    suites = [{"id": "a"}, {"id": "b"}, {"id": "c"}]

    with pytest.raises(SystemExit) as exit_info:
        test_suites.run_suites(suites, fake_run, keep_going=keep_going)

    assert exit_info.value.code != 0
    assert started == expected_ids
