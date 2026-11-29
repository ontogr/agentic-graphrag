"""Integration tests for search_themes over an ingested corpus with entities.

The corpus is two small documents whose named people are extracted by a fake
extractor, so community detection runs without an LLM or a network. The
community reports are mocked, and every theme query is checked against the
passages the tool returns, never against report text.
"""

import importlib.util
from collections.abc import AsyncGenerator, Sequence
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import pytest

from agrag.chunking import Chunker
from agrag.common.data_models.chunk import Chunk
from agrag.common.data_models.community import COMMUNITY_LABEL
from agrag.common.data_models.evidence import (
    EvidenceSearchStatus,
)
from agrag.common.data_models.extraction import (
    ExtractedEntity,
    ExtractedRelation,
    ExtractionResult,
)
from agrag.common.data_models.graph_schema import EntityType, GraphSchema, RelationType
from agrag.common.data_models.theme_search import ThemeEntity, ThemeHit, ThemeResult
from agrag.cypher.entities import validate_identifier
from agrag.cypher.schema import vector_index_name
from agrag.embedding.base import Embedder
from agrag.evidence import fetch_evidence, search_themes
from agrag.ingestion.extract import Extractor
from agrag.ingestion.graph import Graph
from tests.integration._backend import await_indexes, build_test_store
from tests.integration._schema_fixtures import publish_fixture_schema
from tests.integration.retrieval.evidence._corpus import (
    make_document,
)


graspologic_missing = importlib.util.find_spec("graspologic_native") is None

_TEAM_TEXT = (
    "Team Notes. Alice and Bob work at Acme and keep the activity records of "
    "the office."
)
_OFFSITE_TEXT = (
    "Offsite Notes. Alice and Bob joined the Acme offsite at the harbor "
    "lighthouse. Carol and Dave from Globex came too."
)
_OFFSITE_UPDATE = "Offsite Notes. The spring offsite moved to the pier boathouse."
_ORION_TEXT = "Alice and Orion work at Orion."
_PEOPLE = ["alice", "bob", "carol", "dave"]
_ORGS = ["acme", "globex"]


class _TeamEmbedder(Embedder):
    """Bag-of-words-style embedder on four axes for the team corpus."""

    model = "team-bag-of-words"

    async def dimensions(self) -> int:
        """Return the number of axes."""
        return 4

    async def embed(self, texts: Sequence[str]) -> list[list[float]]:
        """Return one count vector per text over the known names and words."""
        words = {"alice": 0, "bob": 0, "carol": 1, "dave": 1, "acme": 2, "globex": 3}
        vectors = []
        for text in texts:
            vector = [0.01] * 4
            for word, axis in words.items():
                if word in text.lower():
                    vector[axis] += 1.0
            vectors.append(vector)
        return vectors


class _TeamExtractor(Extractor):
    """Extractor that finds the named people, their orgs, and WORKS_AT edges."""

    def __init__(self, person_label: str, org_label: str) -> None:
        self._person_label = person_label
        self._org_label = org_label

    async def extract(self, chunk: Chunk, schema: GraphSchema) -> ExtractionResult:
        """Extract known people and orgs found in the chunk text."""
        text_lower = chunk.text.lower()
        entities: list[ExtractedEntity] = []
        person_seen: dict[str, int] = {}
        org_seen: dict[str, int] = {}
        for name in _PEOPLE:
            index = text_lower.find(name)
            if index >= 0:
                person_seen[name] = len(entities)
                entities.append(
                    ExtractedEntity(
                        chunk_id=chunk.id,
                        label=self._person_label,
                        text=name.capitalize(),
                        char_start=index,
                        char_end=index + len(name),
                    )
                )
        for org in _ORGS:
            index = text_lower.find(org)
            if index >= 0:
                org_seen[org] = len(entities)
                entities.append(
                    ExtractedEntity(
                        chunk_id=chunk.id,
                        label=self._org_label,
                        text=org.capitalize(),
                        char_start=index,
                        char_end=index + len(org),
                    )
                )
        relations = [
            ExtractedRelation(
                chunk_id=chunk.id,
                label="WORKS_AT",
                source_index=person_seen[person],
                target_index=org_seen[org],
            )
            for person, org in (("alice", "acme"), ("carol", "globex"))
            if person in person_seen and org in org_seen
        ]
        return ExtractionResult(
            entities=entities, relations=relations, extractor_name="fake"
        )


class _ClashExtractor(Extractor):
    """Extractor that names a person and an organization both Orion."""

    def __init__(self, person_label: str, org_label: str) -> None:
        self._person_label = person_label
        self._org_label = org_label

    async def extract(self, chunk: Chunk, schema: GraphSchema) -> ExtractionResult:
        """Return Alice, the person Orion, and the organization Orion."""
        entities = [
            ExtractedEntity(
                chunk_id=chunk.id,
                label=self._person_label,
                text="Alice",
                char_start=0,
                char_end=5,
            ),
            ExtractedEntity(
                chunk_id=chunk.id,
                label=self._person_label,
                text="Orion",
                char_start=10,
                char_end=15,
            ),
            ExtractedEntity(
                chunk_id=chunk.id,
                label=self._org_label,
                text="Orion",
                char_start=24,
                char_end=29,
            ),
        ]
        relations = [
            ExtractedRelation(
                chunk_id=chunk.id,
                label="WORKS_AT",
                source_index=source,
                target_index=2,
            )
            for source in (0, 1)
        ]
        return ExtractionResult(
            entities=entities, relations=relations, extractor_name="fake"
        )


def _fake_reports(communities: Sequence[object], **_: object) -> list[MagicMock]:
    """Return one fake LLM report per requested community."""
    return [
        MagicMock(
            community_number=index + 1,
            title="LLM Title",
            summary="LLM summary.",
            rating=7.0,
            rating_explanation="ok",
            findings=["f1"],
        )
        for index, _ in enumerate(communities)
    ]


class ThemesEnv:
    """A graph with the team corpus, before or after community detection.

    Attributes:
        store: The connected graph store.
        graph: The graph that wrote the corpus.
        person_label: The entity label used for people.
        org_label: The entity label used for organizations.
        team_key: The key of the team document.
        offsite_key: The key of the offsite document.
    """

    def __init__(
        self,
        store,
        *,
        graph: Graph,
        person_label: str,
        org_label: str,
        team_key: str,
        offsite_key: str,
    ) -> None:
        """Hold the store, the graph, and the two document keys."""
        self.store = store
        self.graph = graph
        self.person_label = person_label
        self.org_label = org_label
        self.team_key = team_key
        self.offsite_key = offsite_key

    @property
    def scope(self) -> frozenset[str]:
        """Return the scope of both documents."""
        return frozenset({self.team_key, self.offsite_key})


async def _cleanup(store, team_key: str, offsite_key: str) -> None:
    """Delete the corpus documents and every community of the run."""
    for key in (team_key, offsite_key):
        await store.execute_write(
            "MATCH (d:Document) WHERE d.document_key = $key "
            "MATCH (d)-[:HAS_PART]->(c:Chunk) DETACH DELETE c",
            {"key": key},
        )
        await store.execute_write(
            "MATCH (d:Document) WHERE d.document_key = $key DETACH DELETE d",
            {"key": key},
        )
    await store.execute_write(f"MATCH (c:{COMMUNITY_LABEL}) DETACH DELETE c", {})


@pytest.fixture
async def themes_env() -> AsyncGenerator[ThemesEnv, None]:
    """Open a graph with the team corpus and no communities yet."""
    run = uuid4().hex[:8]
    person_label = validate_identifier(f"Person_{run}")
    org_label = validate_identifier(f"Org_{run}")
    team_key = f"evidence://{run}/team"
    offsite_key = f"evidence://{run}/offsite"
    schema = GraphSchema(
        name="themes",
        version="1",
        entities=[
            EntityType(label=person_label, description="A person."),
            EntityType(label=org_label, description="An organization."),
        ],
        relations=[
            RelationType(
                label="WORKS_AT",
                description="A person works at an organization.",
                patterns=[(person_label, org_label)],
            )
        ],
    )
    store = build_test_store()
    graph = await Graph.open(
        schema=schema,
        graph_store=store,
        embedder=_TeamEmbedder(),
        extractor=_TeamExtractor(person_label, org_label),
        chunker=Chunker(size=60),
    )
    await await_indexes(store)
    await graph.add(
        documents=[
            make_document(team_key, _TEAM_TEXT),
            make_document(offsite_key, _OFFSITE_TEXT),
        ]
    )
    env = ThemesEnv(
        store,
        graph=graph,
        person_label=person_label,
        org_label=org_label,
        team_key=team_key,
        offsite_key=offsite_key,
    )
    try:
        yield env
    finally:
        try:
            await _cleanup(store, team_key, offsite_key)
        finally:
            await store.close()


async def _detect(env: ThemesEnv, graph: Graph | None = None) -> None:
    """Run community detection with mocked LLM reports.

    Args:
        env: The corpus whose graph runs detection unless ``graph`` is given.
        graph: A graph opened on the current stored schema.
    """
    with patch(
        "agrag.llm.baml_client.b.SummarizeCommunities",
        new_callable=AsyncMock,
        side_effect=_fake_reports,
    ):
        await (graph or env.graph).detect_communities(apply=True)


async def _replace_without_org(env: ThemesEnv) -> None:
    """Store a schema without the organization type used by the reports."""
    schema = GraphSchema(
        name="themes",
        version="2",
        entities=[
            EntityType(label=env.person_label, description="A person."),
        ],
        relations=[],
    )
    await publish_fixture_schema(env.store, schema)


class TestThemeIndexReadiness:
    """Theme search reports whether its Community index can be read."""

    async def test_hidden_community_index_reports_not_ready(
        self,
        themes_env: ThemesEnv,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """A Community vector index that is not ONLINE gives index_not_ready."""
        store = themes_env.store
        name = vector_index_name(COMMUNITY_LABEL, "embedding")
        original = store.list_indexes

        async def list_indexes(*, timeout=None):
            indexes = await original(timeout=timeout)
            return [index for index in indexes if index.name != name]

        monkeypatch.setattr(store, "list_indexes", list_indexes)

        result = await search_themes(
            store,
            _TeamEmbedder(),
            "acme team",
            scope=themes_env.scope,
        )

        assert result.status is EvidenceSearchStatus.INDEX_NOT_READY
        assert result.themes == []


@pytest.mark.skipif(graspologic_missing, reason="graspologic-native missing")
@pytest.mark.usefixtures("community_llm_settings")
class TestSearchThemes:
    """search_themes returns scoped, fetchable passages for detected themes."""

    async def test_result_lists_an_unmatched_scope_entry(
        self, themes_env: ThemesEnv
    ) -> None:
        """A scope key that matches no document is reported on the result."""
        wrong = f"{themes_env.team_key}-missing"
        result = await search_themes(
            themes_env.store,
            _TeamEmbedder(),
            "acme team",
            scope=frozenset({themes_env.team_key, wrong}),
        )

        assert result.unmatched_scope == [wrong]

    async def test_no_match_before_the_first_detection_run(
        self, themes_env: ThemesEnv
    ) -> None:
        """The Community index exists but is empty, so the result is no_match."""
        result = await search_themes(
            themes_env.store,
            _TeamEmbedder(),
            "acme team",
            scope=themes_env.scope,
        )

        assert result.status is EvidenceSearchStatus.NO_MATCH
        assert result.themes == []
        assert result.index_state is not None

    async def test_returns_scoped_passages_that_fetch_resolves(
        self, themes_env: ThemesEnv
    ) -> None:
        """After detection, each theme's passages fetch as complete text."""
        await _detect(themes_env)

        result = await search_themes(
            themes_env.store,
            _TeamEmbedder(),
            "acme team",
            scope=themes_env.scope,
        )

        assert result.status is EvidenceSearchStatus.OK
        assert result.themes
        for theme in result.themes:
            assert set(theme.model_dump()) == {
                "theme_id",
                "score",
                "entities",
                "passages",
            }
            assert theme.passages
            assert len(theme.entities) <= 5
        first_passage = result.themes[0].passages[0]
        fetched = await fetch_evidence(
            themes_env.store,
            [first_passage.evidence_id],
            scope=themes_env.scope,
        )
        assert fetched.outcomes[0].status.value == "ok"
        assert fetched.outcomes[0].text

    async def test_theme_members_carry_name_and_type(
        self, themes_env: ThemesEnv
    ) -> None:
        """Each reported member is an object with a name and an effective type."""
        await _detect(themes_env)

        result = await search_themes(
            themes_env.store,
            _TeamEmbedder(),
            "acme team",
            scope=themes_env.scope,
        )

        assert result.themes
        members = [member for theme in result.themes for member in theme.entities]
        assert members
        assert all(isinstance(member, ThemeEntity) for member in members)
        assert all(member.name and member.type for member in members)

    async def test_each_theme_gets_its_own_passage_limit(
        self, themes_env: ThemesEnv
    ) -> None:
        """A small passage limit still returns both supported communities."""
        await _detect(themes_env)

        result = await search_themes(
            themes_env.store,
            _TeamEmbedder(),
            "acme globex",
            scope=themes_env.scope,
            limit=2,
            support_limit=1,
        )

        assert len(result.themes) == 2
        assert [len(theme.passages) for theme in result.themes] == [1, 1]

    async def test_community_built_before_a_schema_change_is_not_returned(
        self, themes_env: ThemesEnv
    ) -> None:
        """A report whose member type was removed is hidden until detection runs."""
        await _detect(themes_env)
        before = await search_themes(
            themes_env.store,
            _TeamEmbedder(),
            "acme team",
            scope=themes_env.scope,
        )
        assert before.themes

        await _replace_without_org(themes_env)

        after = await search_themes(
            themes_env.store,
            _TeamEmbedder(),
            "acme team",
            scope=themes_env.scope,
        )
        assert after.themes == []

    async def test_narrow_scope_returns_only_that_document(
        self, themes_env: ThemesEnv
    ) -> None:
        """A scope of one document returns only passages of that document."""
        await _detect(themes_env)

        result = await search_themes(
            themes_env.store,
            _TeamEmbedder(),
            "acme team",
            scope=frozenset({themes_env.team_key}),
        )

        assert result.status is EvidenceSearchStatus.OK
        assert result.themes
        document_keys = {
            passage.document_key
            for theme in result.themes
            for passage in theme.passages
        }
        assert document_keys == {themes_env.team_key}

    async def test_deleted_document_disappears_without_rerunning_detection(
        self, themes_env: ThemesEnv
    ) -> None:
        """A soft-deleted document contributes no passage after deletion."""
        await _detect(themes_env)
        await themes_env.graph.delete_document(themes_env.offsite_key)

        result = await search_themes(
            themes_env.store,
            _TeamEmbedder(),
            "acme team",
            scope=themes_env.scope,
        )

        document_keys = {
            passage.document_key
            for theme in result.themes
            for passage in theme.passages
        }
        assert themes_env.offsite_key not in document_keys

    async def test_superseded_text_disappears_without_rerunning_detection(
        self, themes_env: ThemesEnv
    ) -> None:
        """An updated document contributes only passages of its new version."""
        await _detect(themes_env)
        await themes_env.graph.update(themes_env.team_key, text=_OFFSITE_UPDATE)

        result = await search_themes(
            themes_env.store,
            _TeamEmbedder(),
            "acme team",
            scope=themes_env.scope,
        )

        passages = [passage for theme in result.themes for passage in theme.passages]
        assert all(passage.document_key != themes_env.team_key for passage in passages)

    async def test_rebuilt_theme_shows_its_retained_parent_type(
        self, themes_env: ThemesEnv
    ) -> None:
        """Organization members show as their retained parent after it is removed.

        The stored endpoint pairs of a rebuilt report still name Organization, a
        removed type. Each endpoint maps to its visible type, so the report stays.
        """
        run = uuid4().hex[:8]
        group_label = validate_identifier(f"Group_{run}")
        person = EntityType(label=themes_env.person_label, description="A person.")
        group = EntityType(label=group_label, description="A group.")
        org = EntityType(
            label=themes_env.org_label,
            description="An organization.",
            parents=[group_label],
        )
        works_at = RelationType(
            label="WORKS_AT",
            description="A person works at an organization.",
            patterns=[(themes_env.person_label, themes_env.org_label)],
        )
        with_parent = await Graph.open(
            schema=GraphSchema(
                name="themes",
                version="2",
                entities=[person, group, org],
                relations=[works_at],
            ),
            graph_store=themes_env.store,
            embedder=_TeamEmbedder(),
            extractor=_TeamExtractor(themes_env.person_label, themes_env.org_label),
            chunker=Chunker(size=60),
        )
        await _detect(themes_env, with_parent)

        reduced = await Graph.open(
            schema=GraphSchema(
                name="themes",
                version="3",
                entities=[person, group],
                relations=[
                    RelationType(
                        label="WORKS_AT",
                        description="A person works at a group.",
                        patterns=[(themes_env.person_label, group_label)],
                    )
                ],
            ),
            graph_store=themes_env.store,
            embedder=_TeamEmbedder(),
            extractor=_TeamExtractor(themes_env.person_label, themes_env.org_label),
            chunker=Chunker(size=60),
            replace_schema=True,
        )
        await _detect(themes_env, reduced)

        result = await search_themes(
            themes_env.store,
            _TeamEmbedder(),
            "acme team",
            scope=themes_env.scope,
        )

        members = [member for theme in result.themes for member in theme.entities]
        assert any(member.type == group_label for member in members)

    async def test_same_name_under_two_types_shows_both_members(
        self, themes_env: ThemesEnv
    ) -> None:
        """A person and an organization with one name are both listed as members."""
        orion_key = f"evidence://{uuid4().hex[:8]}/orion"
        clash = Graph(
            schema=GraphSchema(
                name="themes",
                version="1",
                entities=[
                    EntityType(label=themes_env.person_label, description="A person."),
                    EntityType(
                        label=themes_env.org_label, description="An organization."
                    ),
                ],
                relations=[
                    RelationType(
                        label="WORKS_AT",
                        description="A person works at an organization.",
                        patterns=[(themes_env.person_label, themes_env.org_label)],
                    )
                ],
            ),
            graph_store=themes_env.store,
            embedder=_TeamEmbedder(),
            extractor=_ClashExtractor(themes_env.person_label, themes_env.org_label),
            chunker=Chunker(size=60),
        )
        await clash.add(documents=[make_document(orion_key, _ORION_TEXT)])
        await _detect(themes_env, clash)

        result = await search_themes(
            themes_env.store,
            _TeamEmbedder(),
            "acme team",
            scope=frozenset({themes_env.team_key, themes_env.offsite_key, orion_key}),
        )

        orion_members = {
            (member.name, member.type)
            for theme in result.themes
            for member in theme.entities
            if member.name == "Orion"
        }
        assert orion_members == {
            ("Orion", themes_env.person_label),
            ("Orion", themes_env.org_label),
        }


@pytest.mark.skipif(graspologic_missing, reason="graspologic-native missing")
@pytest.mark.usefixtures("community_llm_settings")
class TestThemeFreshness:
    """Theme results carry the stale-version marker of their corpus."""

    async def test_theme_ids_stay_stable_across_calls(
        self, themes_env: ThemesEnv
    ) -> None:
        """Two searches with the same query return the same theme ids."""
        await _detect(themes_env)

        first: ThemeResult = await search_themes(
            themes_env.store,
            _TeamEmbedder(),
            "acme team",
            scope=themes_env.scope,
        )
        second: ThemeResult = await search_themes(
            themes_env.store,
            _TeamEmbedder(),
            "acme team",
            scope=themes_env.scope,
        )

        assert [theme.theme_id for theme in first.themes] == [
            theme.theme_id for theme in second.themes
        ]
        assert first.failures == []
        assert all(isinstance(theme, ThemeHit) for theme in first.themes)
