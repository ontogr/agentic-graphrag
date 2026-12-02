"""Tests for average-linkage clustering over entity distances.

Covers average linkage resisting the chaining that would pull distant
members together through a shared neighbor, the empty and singleton edge
cases, and the deferred SciPy import.
"""

import subprocess
import sys
from uuid import UUID, uuid4

import numpy as np
import pytest

from agrag.ingestion._clustering import average_linkage_clusters


def _distances(entries: dict[tuple[int, int], float], count: int) -> np.ndarray:
    """Build a square symmetric distance matrix, defaulting to far apart."""
    matrix = np.ones((count, count))
    for index in range(count):
        matrix[index, index] = 0.0
    for (left, right), distance in entries.items():
        matrix[left, right] = distance
        matrix[right, left] = distance
    return matrix


def _group_of(groups: list[list[UUID]], id_: UUID) -> list[UUID]:
    """Return the group containing an id."""
    return next(group for group in groups if id_ in group)


class TestAverageLinkageClusters:
    """average_linkage_clusters cuts average-linkage groups at a distance."""

    def test_returns_tight_pairs_and_distant_singleton_in_input_order(self) -> None:
        """Interleaved pairs follow input order within and across clusters."""
        first, second, singleton, fourth, fifth = [
            UUID(int=value) for value in (5, 3, 1, 4, 2)
        ]
        distances = _distances({(0, 3): 0.25, (1, 4): 0.125}, 5)

        groups = average_linkage_clusters(
            [first, second, singleton, fourth, fifth], distances, cut_distance=0.25
        )

        assert groups == [[first, fourth], [second, fifth], [singleton]]

    @pytest.mark.parametrize(("distance", "merges"), [(0.25, True), (0.3125, False)])
    def test_pair_merges_at_cut_but_not_above(
        self, distance: float, merges: bool
    ) -> None:
        """The cut includes merges at exactly its height."""
        first, second = uuid4(), uuid4()
        distances = _distances({(0, 1): distance}, 2)

        groups = average_linkage_clusters([first, second], distances, cut_distance=0.25)

        assert groups == ([[first, second]] if merges else [[first], [second]])

    @pytest.mark.parametrize(
        ("cut_distance", "merges"), [(0.375, True), (0.3125, False)]
    )
    def test_merges_at_mean_distance_to_existing_pair(
        self, cut_distance: float, merges: bool
    ) -> None:
        """The third id joins the pair at a mean distance of 0.375."""
        first, second, third = uuid4(), uuid4(), uuid4()
        distances = _distances({(0, 1): 0.125, (0, 2): 0.25, (1, 2): 0.5}, 3)

        groups = average_linkage_clusters(
            [first, second, third], distances, cut_distance=cut_distance
        )

        assert groups == (
            [[first, second, third]] if merges else [[first, second], [third]]
        )

    def test_imports_scipy_only_when_clustering_runs(self) -> None:
        """Importing the module leaves SciPy unloaded until a call needs it."""
        script = (
            "import sys\n"
            "import uuid\n"
            "import numpy as np\n"
            "import agrag.ingestion._clustering as clustering\n"
            "before = 'scipy' in sys.modules\n"
            "clustering.average_linkage_clusters(\n"
            "    [uuid.uuid4(), uuid.uuid4()],\n"
            "    np.array([[0.0, 0.1], [0.1, 0.0]]),\n"
            "    cut_distance=0.2,\n"
            ")\n"
            "print(before, 'scipy' in sys.modules)\n"
        )

        result = subprocess.run(
            [sys.executable, "-c", script],
            capture_output=True,
            text=True,
            check=True,
        )

        assert result.stdout.strip() == "False True"

    def test_chaining_does_not_merge_distant_members(self) -> None:
        """A-B and B-C close but A-C far keeps A and C in separate groups."""
        first, middle, last = uuid4(), uuid4(), uuid4()
        distances = _distances({(0, 1): 0.01, (1, 2): 0.01, (0, 2): 0.5}, 3)

        groups = average_linkage_clusters(
            [first, middle, last], distances, cut_distance=0.05
        )

        assert _group_of(groups, first) is not _group_of(groups, last)

    def test_single_id_returns_singleton(self) -> None:
        """One id needs no linkage computation."""
        id_ = uuid4()

        assert average_linkage_clusters([id_], np.zeros((1, 1)), cut_distance=0.05) == [
            [id_]
        ]

    def test_empty_returns_empty(self) -> None:
        """No ids produce no groups."""
        assert average_linkage_clusters([], np.zeros((0, 0)), cut_distance=0.05) == []
