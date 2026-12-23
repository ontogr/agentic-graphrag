"""Integration test for community detection over joined mentions.

Three passages each name the same person and the same place, with a relation
between them. Answering the name question joins the mentions of each name into
one group. Community detection must see two points, not six.
"""

from uuid import uuid4

from agrag.common.data_models.client_work import PendingWorkKind, WorkResult
from agrag.common.data_models.graph_schema import (
    EntityType,
    GraphSchema,
    PropertySpec,
    RelationType,
)
from agrag.cypher.entities import validate_identifier
from agrag.graphdb.base import GraphStore
from agrag.graphdb.entity_groups import read_entity_groups
from agrag.ingestion.graph import Graph
from agrag.ingestion.settings import ExtractionSettings
from tests.integration._backend import isolated_test_store
from tests.integration.ingestion._name_answers import (
    FamilyEmbedder,
    cards,
    raw_ids,
    submit_groups,
)
from tests.integration.ingestion.test_schema_change_update import _document


_FILLER = "filler words " * 180
_MARA = "Mara Voss"
_HARROW = "Harrow"
_MARA_DESCRIPTION = "Mara who works at the mill."
_HARROW_DESCRIPTION = "The town with the mill."


def _schema(label: str) -> GraphSchema:
    """Return a schema with one entity label and one relation type."""
    return GraphSchema(
        name="community-groups",
        version="1",
        entities=[
            EntityType(
                label=label,
                description="A person or a place.",
                properties={"description": PropertySpec(type="string")},
            )
        ],
        relations=[
            RelationType(
                label="RELATED_TO",
                description="The two are related.",
                patterns=[(label, label)],
            )
        ],
    )


async def _open(store: GraphStore, label: str) -> Graph:
    """Open a client-mode graph whose extraction comes from submitted replies."""
    return await Graph.open(
        schema=_schema(label),
        graph_store=store,
        embedder=FamilyEmbedder(["Mara", "Harrow"]),
        extraction_settings=ExtractionSettings(mode="llm", client_work=True),
    )


def _passage(index: int, sentence: str) -> str:
    """Return one passage, long enough to be a chunk of its own."""
    return f"Passage {index}: {sentence} {_FILLER}"


async def _submit_replies(graph: Graph, label: str) -> None:
    """Answer each pending passage with two entities and a relation."""
    batch = await graph.list_pending_work(PendingWorkKind.EXTRACTION, limit=50)
    results = [
        WorkResult(
            item_id=item.item_id,
            content_version=item.content_version,
            output={
                "entities": [
                    {
                        "label": label,
                        "text": _MARA,
                        "description": _MARA_DESCRIPTION,
                    },
                    {
                        "label": label,
                        "text": _HARROW,
                        "description": _HARROW_DESCRIPTION,
                    },
                ],
                "relations": [
                    {
                        "label": "RELATED_TO",
                        "source_text": _MARA,
                        "target_text": _HARROW,
                    }
                ],
            },
        )
        for item in batch.items
    ]
    assert results
    outcome = await graph.submit_work_results(PendingWorkKind.EXTRACTION, results)
    assert outcome.accepted == len(results)


async def _settle_names(graph: Graph) -> None:
    """Join each name's mentions into one group, keeping the two names apart."""
    while True:
        batch = await graph.list_pending_work(
            PendingWorkKind.MATCH_VERIFICATION, limit=50
        )
        if not batch.items:
            return
        for item in batch.items:
            if item.item_id.startswith("name:"):
                numbers = list(range(1, len(cards(item)) + 1))
                outcome = await submit_groups(graph, item, [numbers])
            else:
                uncertain = [int(str(card["number"])) for card in cards(item)]
                outcome = await submit_groups(graph, item, [], uncertain=uncertain)
            assert outcome.accepted == 1, outcome.errors


class TestCommunitiesOfGroups:
    """Community detection clusters groups rather than single mentions."""

    async def test_joined_mentions_are_one_point(self) -> None:
        """Three joined mentions of one name are one point in a community."""
        async with isolated_test_store() as (store, _):
            label = validate_identifier(f"Person_{uuid4().hex[:8]}")
            graph = await _open(store, label)
            sentences = [
                "Mara Voss met Harrow at the mill.",
                "Mara Voss spoke with Harrow in the square.",
                "Mara Voss wrote to Harrow about the mill.",
            ]
            await graph.add(
                documents=[
                    _document(
                        "joined-mentions",
                        "\n\n".join(
                            _passage(index, sentence)
                            for index, sentence in enumerate(sentences, 1)
                        ),
                    )
                ]
            )
            await _submit_replies(graph, label)
            await _settle_names(graph)

            mara_ids = await raw_ids(store, label, _MARA)
            harrow_ids = await raw_ids(store, label, _HARROW)
            assert len(mara_ids) == 3
            assert len(harrow_ids) == 3
            groups = await read_entity_groups(store, mara_ids + harrow_ids)
            shown_ids = {group.shown_id for group in groups.values()}
            assert len(shown_ids) == 2

            report = await graph.detect_communities(apply=False)
            assert len(report.communities) == 1
            community = report.communities[0]
            assert set(community.member_ids) == set(mara_ids + harrow_ids)
            assert shown_ids <= set(community.member_ids)
            assert community.internal_weight == 3.0
