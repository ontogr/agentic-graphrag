"""Check that every integration test file is selected by a CI suite."""

import importlib.util
from pathlib import Path

import pytest


_SCRIPT = Path(__file__).parents[2] / ".github" / "scripts" / "check_test_suites.py"
_SPEC = importlib.util.spec_from_file_location("check_test_suites", _SCRIPT)
assert _SPEC is not None and _SPEC.loader is not None
check_test_suites = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(check_test_suites)


def _write_files(root: Path, relative_paths: list[str]) -> None:
    for relative in relative_paths:
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("", encoding="utf-8")


@pytest.mark.parametrize(
    ("files", "inventory", "missing"),
    [
        pytest.param(
            [
                "tests/integration/graphdb/nested/test_b.py",
                "tests/integration/other/test_c.py",
            ],
            {"integration": [{"id": "graph", "paths": "tests/integration/graphdb"}]},
            ["tests/integration/other/test_c.py"],
            id="directory_entry_covers_nested_files",
        ),
        pytest.param(
            [
                "tests/integration/graphdb/test_a.py",
                "tests/integration/graphdb/test_b.py",
            ],
            {
                "integration": [
                    {"id": "a", "paths": "tests/integration/graphdb/test_a.py"}
                ]
            },
            ["tests/integration/graphdb/test_b.py"],
            id="file_entry_covers_only_that_file",
        ),
        pytest.param(
            [
                "tests/integration/graphdb/test_a.py",
                "tests/integration/graphdb/test_b.py",
            ],
            {
                "integration": [
                    {
                        "id": "graph",
                        "paths": "tests/integration/graphdb "
                        "--ignore=tests/integration/graphdb/test_a.py",
                    }
                ]
            },
            ["tests/integration/graphdb/test_a.py"],
            id="ignored_file_is_unlisted_when_no_other_suite_selects_it",
        ),
        pytest.param(
            [
                "tests/integration/graphdb/test_a.py",
                "tests/integration/graphdb/test_b.py",
            ],
            {
                "integration": [
                    {
                        "id": "graph",
                        "paths": "tests/integration/graphdb "
                        "--ignore=tests/integration/graphdb/test_a.py",
                    },
                    {"id": "a", "paths": "tests/integration/graphdb/test_a.py"},
                ]
            },
            [],
            id="file_ignored_in_one_suite_is_covered_by_another",
        ),
        pytest.param(
            [
                "tests/integration/graphdb/test_a.py",
                "tests/integration/graphdb/test_b.py",
            ],
            {
                "integration": [
                    {
                        "id": "a",
                        "paths": "tests/integration/graphdb/test_a.py "
                        '-k "tests/integration/graphdb/test_b.py"',
                    }
                ]
            },
            ["tests/integration/graphdb/test_b.py"],
            id="keyword_expression_is_not_a_path",
        ),
        pytest.param(
            ["tests/integration/graphdb/test_a.py"],
            {"pr": [{"id": "pr-a", "paths": "tests/integration/graphdb/test_a.py"}]},
            ["tests/integration/graphdb/test_a.py"],
            id="pr_subset_does_not_count_as_coverage",
        ),
        pytest.param(
            [
                "tests/integration/graphdb/conftest.py",
                "tests/integration/graphdb/_helper.py",
                "tests/integration/graphdb/__init__.py",
            ],
            {"integration": []},
            [],
            id="non_test_modules_are_not_checked",
        ),
    ],
)
def test_reports_only_test_files_that_no_suite_selects(
    tmp_path: Path,
    files: list[str],
    inventory: dict[str, list[dict[str, str]]],
    missing: list[str],
) -> None:
    """Only test_*.py files that no integration or e2e suite selects are reported."""
    _write_files(tmp_path, files)

    unlisted = check_test_suites.unlisted_test_files(tmp_path, inventory)

    assert unlisted == [tmp_path / path for path in missing]
