"""Readers show two mentions that were joined as one person.

Two documents name one invented person, each with a different relation. The
name question is answered, so the two mentions are one group. Entity search,
exploration and the community view each show that person once, with the
passages of both documents as sources.
"""

import importlib.util
from collections.abc import Sequence
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import pytest

from agrag.common.data_models.evidence import EvidenceSearchMode
from agrag.common.data_models.graph_schema import (
    EntityType,
    GraphSchema,
    RelationType,
)
from agrag.cypher.entities import validate_identifier
from agrag.evidence import entity_search, explore_relationships, search_themes
from agrag.ingestion.graph import Graph
from agrag.ingestion.settings import ExtractionSettings
from tests.integration._backend import isolated_test_store
from tests.integration._matching import configure_server_model, join_marked
from tests.integration.ingestion.test_schema_change_update import (
    _document,
    _KeywordExtractor,
)
from tests.integration.retrieval.evidence._corpus import BagOfWordsEmbedder


graspologic_missing = importlib.util.find_spec("graspologic_native") is None

_PERSON = "Mara Voss"
_FIRST_KEY = "joined://first"
_SECOND_KEY = "joined://second"


def _one_report_per_community(
    communities: Sequence[object], **_: object
) -> list[MagicMock]:
    """Return one report for each community, titled with the person's name."""
    return [
        MagicMock(
            community_number=index + 1,
            title=_PERSON,
            summary=f"{_PERSON} lives in Harrow and visits Lisbon.",
            rating=7.0,
            rating_explanation="ok",
            findings=["Lives in Harrow."],
        )
        for index, _ in enumerate(communities)
    ]


def _schema(person: str, place: str) -> GraphSchema:
    """Return a schema of people and places, joined by two relations."""
    return GraphSchema(
        name="joined-mentions",
        version="1",
        entities=[
            EntityType(label=person, description="A person."),
            EntityType(label=place, description="A place."),
        ],
        relations=[
            RelationType(
                label="LIVES_IN",
                description="A person lives in a place.",
                patterns=[(person, place)],
            ),
            RelationType(
                label="VISITS",
                description="A person visits a place.",
                patterns=[(person, place)],
            ),
        ],
    )


@pytest.mark.skipif(graspologic_missing, reason="graspologic-native missing")
@pytest.mark.usefixtures("community_llm_settings")
class TestJoinedMentions:
    """Two mentions joined into one person are read as one person."""

    async def test_readers_show_the_person_once_with_both_documents(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Search, exploration and the community show one person and both sources."""
        configure_server_model(monkeypatch, join_marked(_PERSON))
        async with isolated_test_store() as (store, _):
            person = validate_identifier(f"Person_{uuid4().hex[:8]}")
            place = validate_identifier(f"Place_{uuid4().hex[:8]}")
            graph = await Graph.open(
                schema=_schema(person, place),
                graph_store=store,
                embedder=BagOfWordsEmbedder(),
                extractor=_KeywordExtractor(
                    {
                        "k0": (person, _PERSON),
                        "k1": (person, _PERSON),
                        "k2": (place, "Harrow"),
                        "k3": (place, "Lisbon"),
                    },
                    relations=[
                        ("LIVES_IN", "k0", "k2"),
                        ("VISITS", "k1", "k3"),
                    ],
                ),
                extraction_settings=ExtractionSettings(mode="gliner"),
            )
            keys = frozenset({_FIRST_KEY, _SECOND_KEY})
            await graph.add(
                documents=[_document(_FIRST_KEY, "k0 lives in k2 by the mill.")]
            )
            await graph.add(
                documents=[_document(_SECOND_KEY, "k1 visits k3 each spring.")]
            )

            found = await entity_search(
                store,
                BagOfWordsEmbedder(),
                _PERSON,
                scope=keys,
                labels=[person],
                mode=EvidenceSearchMode.LEXICAL,
            )
            (hit,) = found.hits
            assert hit.name == _PERSON
            assert {passage.document_key for passage in hit.support} == keys

            explored = await explore_relationships(store, hit.entity_id, scope=keys)
            assert explored.root is not None
            assert explored.root.name == _PERSON
            assert {edge.relation_type for edge in explored.edges} == {
                "LIVES_IN",
                "VISITS",
            }
            assert {
                passage.document_key
                for edge in explored.edges
                for passage in edge.evidence
            } == keys

            with patch(
                "agrag.llm.baml_client.b.SummarizeCommunities",
                new_callable=AsyncMock,
                side_effect=_one_report_per_community,
                create=True,
            ):
                await graph.detect_communities(apply=True)
            themes = await search_themes(
                store, BagOfWordsEmbedder(), _PERSON, scope=keys
            )
            shown = [
                theme
                for theme in themes.themes
                if any(entity.name == _PERSON for entity in theme.entities)
            ]
            (theme,) = shown
            assert [entity.name for entity in theme.entities].count(_PERSON) == 1
            assert {passage.document_key for passage in theme.passages} == keys
