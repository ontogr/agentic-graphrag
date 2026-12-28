"""Integration tests for looking up stated relations under a document scope."""

from typing import Any

import pytest

from agrag.evidence import SearchCursorError, fetch_evidence, find_relations
from agrag.graphdb.base import GraphStore
from agrag.ingestion.graph import Graph
from tests.integration.retrieval.evidence._scripted import (
    NEIGHBOURS,
    OPEN_SCOPE,
)


class TestFindRelations:
    """Stated relations are listed with their quotes, and nothing hidden shows."""

    async def test_a_mirrored_relation_is_one_record_under_both_ids(
        self, mill: tuple[GraphStore, Graph]
    ) -> None:
        """One statement is listed once, and the other stored id still finds it."""
        store, _ = mill
        found = await find_relations(
            store, scope=OPEN_SCOPE, relation_types=["NEIGHBOUR_OF"]
        )
        [relation] = found.relations
        by_mirror = await find_relations(
            store, scope=OPEN_SCOPE, relation_ids=[relation.mirror_id]
        )
        backwards = await find_relations(
            store,
            scope=OPEN_SCOPE,
            source_id=relation.target.entity_id,
            target_id=relation.source.entity_id,
            relation_types=["NEIGHBOUR_OF"],
        )
        [support] = relation.support
        fetched = await fetch_evidence(
            store, [support.quote_source.evidence_id], scope=OPEN_SCOPE
        )

        assert by_mirror.relations == [relation] == backwards.relations
        assert [item.text for item in fetched.outcomes] == [NEIGHBOURS]

    async def test_a_relation_outside_the_scope_is_not_listed_or_counted(
        self, mill: tuple[GraphStore, Graph]
    ) -> None:
        """Only the statements of documents in scope are counted."""
        store, _ = mill
        found = await find_relations(store, scope=OPEN_SCOPE, relation_types=["TRUSTS"])

        assert found.total == 2
        assert {(r.source.name, r.target.name) for r in found.relations} == {
            ("Ada Brook", "Ren Hale"),
            ("Ren Hale", "Ada Brook"),
        }

    async def test_a_cursor_continues_until_the_records_change(
        self, mill: tuple[GraphStore, Graph]
    ) -> None:
        """Relations of the old state are not followed by those of the new one."""
        store, _ = mill
        ask: dict[str, Any] = {"scope": OPEN_SCOPE, "relation_types": ["TRUSTS"]}
        every = await find_relations(store, **ask)
        first = await find_relations(store, limit=1, **ask)
        rest = await find_relations(store, cursor=first.next_cursor, **ask)
        await store.execute_write(
            "MATCH ()-[r:TRUSTS]->() SET r.confidence = 0.5 RETURN count(r) AS n"
        )

        with pytest.raises(SearchCursorError) as error:
            await find_relations(store, cursor=first.next_cursor, **ask)

        assert first.relations + rest.relations == every.relations
        assert error.value.reason == "stale"
