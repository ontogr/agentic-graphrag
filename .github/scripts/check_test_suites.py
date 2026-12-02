"""Fail when an integration test file is not selected by any CI suite."""

import json
import shlex
import sys
from pathlib import Path
from typing import TypedDict


ROOT = Path(__file__).resolve().parents[2]
INVENTORY = Path(__file__).with_name("test_suites.json")
# The pr group selects subsets of these groups, so it cannot cover a file alone.
COVERING_GROUPS = ("integration", "e2e")


class Suite(TypedDict):
    """One suite entry in test_suites.json."""

    id: str
    paths: str


def unlisted_test_files(root: Path, inventory: dict[str, list[Suite]]) -> list[Path]:
    """Return the integration test files that no covering suite selects.

    Args:
        root: Repository root that the suite paths are relative to.
        inventory: The parsed test_suites.json.

    Returns:
        The test_*.py files under tests/integration that no suite in the
        integration or e2e group selects, in sorted order.
    """
    tests = sorted((root / "tests" / "integration").rglob("test_*.py"))
    covered: set[Path] = set()
    for group in COVERING_GROUPS:
        for suite in inventory.get(group, []):
            covered.update(_selected_tests(root, suite["paths"], tests))
    return [path for path in tests if path not in covered]


def _selected_tests(root: Path, paths: str, tests: list[Path]) -> set[Path]:
    included: list[Path] = []
    ignored: list[Path] = []
    arguments = iter(shlex.split(paths))
    for argument in arguments:
        if argument == "-k":
            next(arguments, None)
        elif argument.startswith("--ignore="):
            ignored.append(root / argument.removeprefix("--ignore="))
        elif not argument.startswith("-"):
            included.append(root / argument)
    return {
        test
        for test in tests
        if _is_under_any(test, included) and not _is_under_any(test, ignored)
    }


def _is_under_any(test: Path, targets: list[Path]) -> bool:
    return any(test == target or target in test.parents for target in targets)


def main() -> int:
    """Print the unlisted integration test files and return a failing code if any."""
    inventory = json.loads(INVENTORY.read_text(encoding="utf-8"))
    unlisted = unlisted_test_files(ROOT, inventory)
    if not unlisted:
        return 0
    print(
        "Add these files to a suite in .github/scripts/test_suites.json:",
        file=sys.stderr,
    )
    for path in unlisted:
        print(f"  {path.relative_to(ROOT).as_posix()}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
