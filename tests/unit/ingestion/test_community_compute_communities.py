"""Tests for compute_communities clustering and importance signals."""

from collections import namedtuple
from unittest.mock import MagicMock, patch
from uuid import uuid4

from agrag.ingestion.community import compute_communities


HC = namedtuple(  # type: ignore[misc]
    "HC",
    ["node", "cluster", "parent_cluster", "level", "is_final_cluster"],
)


def _graspologic_native_returning(mock_clusters: list) -> MagicMock:
    """Return a mocked graspologic_native module yielding mock_clusters."""
    return MagicMock(hierarchical_leiden=MagicMock(return_value=mock_clusters))


class TestComputeCommunities:
    """compute_communities level filtering, singleton exclusion, weights, ordering."""

    def test_level_filtering_and_singleton_exclusion(self) -> None:
        """Only level 0 kept; singleton clusters excluded."""
        ids = [str(uuid4()) for _ in range(5)]
        a, b, c, d, e = ids
        mock_clusters = [
            HC(node=a, cluster=0, parent_cluster=None, level=0, is_final_cluster=True),
            HC(node=b, cluster=0, parent_cluster=None, level=0, is_final_cluster=True),
            HC(node=c, cluster=1, parent_cluster=None, level=0, is_final_cluster=True),
            HC(node=d, cluster=1, parent_cluster=None, level=0, is_final_cluster=True),
            HC(node=e, cluster=2, parent_cluster=None, level=0, is_final_cluster=True),
            HC(
                node=a, cluster=10, parent_cluster=None, level=1, is_final_cluster=False
            ),
        ]
        edges = [(a, b, 2.0, "KNOWS"), (c, d, 1.0, "KNOWS")]
        with patch.dict(
            "sys.modules",
            {"graspologic_native": _graspologic_native_returning(mock_clusters)},
        ):
            comms = compute_communities(edges, max_cluster_size=10)
            assert len(comms) == 2
            assert {
                tuple(sorted(str(member_id) for member_id in community.member_ids))
                for community in comms
            } == {tuple(sorted(pair)) for pair in ((a, b), (c, d))}

    def test_internal_weight_only_internal_edges(self) -> None:
        """Only edges between two members of one community add to its weight."""
        ids = [str(uuid4()) for _ in range(5)]
        a, b, c, d, unclustered = ids
        mock_clusters = [
            HC(node=n, cluster=i, parent_cluster=None, level=0, is_final_cluster=True)
            for n, i in ((a, 0), (b, 0), (c, 1), (d, 1))
        ]
        edges = [
            (a, b, 2.0, "KNOWS"),
            (c, d, 1.0, "KNOWS"),
            (a, c, 5.0, "KNOWS"),
            (a, unclustered, 9.0, "KNOWS"),
        ]
        with patch.dict(
            "sys.modules",
            {"graspologic_native": _graspologic_native_returning(mock_clusters)},
        ):
            comms = compute_communities(edges)
        assert {
            frozenset(str(m) for m in co.member_ids): co.internal_weight for co in comms
        } == {frozenset({a, b}): 2.0, frozenset({c, d}): 1.0}

    def test_member_ordering_by_local_weight(self) -> None:
        """member_ids follow local weight, not the clustering output order."""
        ids = [str(uuid4()) for _ in range(3)]
        x, y, z = ids
        mock_clusters = [
            HC(node=n, cluster=5, parent_cluster=None, level=0, is_final_cluster=True)
            for n in (z, y, x)
        ]
        edges = [(x, y, 10.0, "KNOWS"), (x, z, 1.0, "KNOWS")]
        with patch.dict(
            "sys.modules",
            {"graspologic_native": _graspologic_native_returning(mock_clusters)},
        ):
            comms = compute_communities(edges)
            assert [str(m) for m in comms[0].member_ids] == [x, y, z]
