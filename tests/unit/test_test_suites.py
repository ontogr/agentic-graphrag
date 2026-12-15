"""Check which suites the CI suite runner starts for the nightly and smoke jobs."""

import importlib.util
import json
import subprocess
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


@pytest.mark.parametrize("backend", ["neo4j", "falkordb"])
def test_backend_option_runs_only_that_backends_smoke_suites(
    monkeypatch: pytest.MonkeyPatch, backend: str
) -> None:
    """Each pull request smoke job runs its own backend and no other."""
    started: list[tuple[str, str]] = []

    def fake_run(command: list[str], **kwargs) -> subprocess.CompletedProcess:
        env = kwargs["env"]
        started.append((env["AGRAG_TEST_SUITE_ID"], env["AGRAG_TEST_BACKENDS"]))
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(test_suites.subprocess, "run", fake_run)
    monkeypatch.setattr(sys, "argv", ["test_suites.py", "--backend", backend, "pr"])

    test_suites.main()

    expected = [s["id"] for s in _inventory()["pr"] if s["backend"] == backend]
    assert started == [(suite_id, backend) for suite_id in expected]


def test_keep_going_runs_every_suite_and_still_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """One failing smoke suite does not hide the results of the ones after it."""
    started: list[str] = []

    def fake_run(command: list[str], **kwargs) -> subprocess.CompletedProcess:
        started.append(kwargs["env"]["AGRAG_TEST_SUITE_ID"])
        return subprocess.CompletedProcess(command, int(len(started) == 1))

    monkeypatch.setattr(test_suites.subprocess, "run", fake_run)
    argv = ["test_suites.py", "--keep-going", "--backend", "falkordb", "pr"]
    monkeypatch.setattr(sys, "argv", argv)

    with pytest.raises(SystemExit) as exit_info:
        test_suites.main()

    assert exit_info.value.code != 0
    assert started == [
        s["id"] for s in _inventory()["pr"] if s["backend"] == "falkordb"
    ]
