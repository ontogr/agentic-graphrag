"""Tests for entity merge planning in agrag.ingestion.merge.

Covers canonical-name selection, per-property resolution strategies and
rules, description joining, property merging, and full merge-plan computation.
"""

from collections.abc import Callable
from datetime import UTC, datetime
from unittest.mock import AsyncMock
from uuid import NAMESPACE_OID, UUID, uuid4, uuid5

import pytest

from agrag.common.data_models.entity import Entity
from agrag.common.data_models.extraction import ExtractedEntity
from agrag.common.data_models.graph_schema import (
    EntityType,
    GraphSchema,
    PropertySpec,
)
from agrag.ingestion.merge import (
    PropertyRules,
    PropertyStrategy,
    apply_merge,
    compute_merge,
    mentioned_in_id,
    merge_properties,
    next_chunk_id,
    part_edge_id,
    relation_id,
    resolve_description,
    select_canonical,
)


def _entity(
    *,
    label: str = "Person",
    name: str = "Ada",
    properties: dict[str, object] | None = None,
    entity_id: UUID | None = None,
    created_at: datetime | None = None,
    merge_count: int = 1,
    source_chunk_ids: list[UUID] | None = None,
) -> Entity:
    """Build a minimal Entity for tests."""
    return Entity(
        id=entity_id or uuid4(),
        created_at=created_at or datetime.now(UTC),
        label=label,
        name=name,
        properties=properties or {},
        merge_count=merge_count,
        source_chunk_ids=source_chunk_ids or [],
    )


def _mention(
    text: str = "Ada",
    label: str = "Person",
    chunk_id: UUID | None = None,
    properties: dict[str, object] | None = None,
) -> ExtractedEntity:
    """Build a minimal ExtractedEntity."""
    return ExtractedEntity(
        chunk_id=chunk_id or uuid4(),
        label=label,
        text=text,
        char_start=0,
        char_end=len(text) or 1,
        properties=properties or {},
    )


def _schema(
    label: str = "Person",
    properties: dict[str, PropertySpec] | None = None,
) -> GraphSchema:
    """Build a schema with one entity type."""
    return GraphSchema(
        name="test",
        version="1",
        entities=[
            EntityType(
                label=label,
                description="test",
                properties=properties or {},
            )
        ],
        relations=[],
    )


class TestSelectCanonical:
    """select_canonical tiebreaks."""

    def test_tiebreak_by_created_at(self) -> None:
        """Earlier created_at wins when completeness ties."""
        t1 = datetime(2020, 1, 1, tzinfo=UTC)
        t2 = datetime(2020, 1, 2, tzinfo=UTC)
        e1 = _entity(name="later", created_at=t2, properties={})
        e2 = _entity(name="earlier", created_at=t1, properties={})
        survivor, rest = select_canonical([e1, e2], None)
        assert survivor.id == e2.id
        assert rest[0].id == e1.id

    def test_tiebreak_by_lexicographic_id(self) -> None:
        """Lexicographically smallest id wins when time ties."""
        now = datetime(2020, 1, 1, tzinfo=UTC)
        id_a = UUID("00000000-0000-0000-0000-000000000001")
        id_b = UUID("00000000-0000-0000-0000-000000000002")
        e_a = _entity(entity_id=id_a, created_at=now, name="a")
        e_b = _entity(entity_id=id_b, created_at=now, name="b")
        survivor, rest = select_canonical([e_b, e_a], None)
        assert survivor.id == id_a
        assert rest[0].id == id_b


class TestResolveDescription:
    """resolve_description joins description parts."""

    @pytest.mark.parametrize(
        ("candidates", "expected", "conflicted"),
        [
            (["A | B", "A"], "A | B", True),
            (["A | A | B"], "A | B", False),
            (["a" * 1995, "b" * 10], "a" * 1995, True),
            (["x" * 2500, "y"], "x" * 2000, True),
            ([], None, False),
        ],
        ids=[
            "repeat-across-merges",
            "repeat-within-one-candidate",
            "later-part-over-the-cap",
            "first-part-over-the-cap",
            "no-candidates",
        ],
    )
    async def test_joins_parts_without_repeats_within_the_cap(
        self, candidates: list[str], expected: str | None, conflicted: bool
    ) -> None:
        """Repeats collapse in order and later parts that do not fit are left out."""
        value, was_conflicted = await resolve_description(candidates)
        assert value == expected
        assert was_conflicted is conflicted


class TestMergeProperties:
    """merge_properties with description and non-description fields."""

    async def test_resolves_each_field_and_reports_only_conflicts(self) -> None:
        """Keep first values, pass unique ones to rules and join descriptions."""
        props, conflicts = await merge_properties(
            [
                {
                    "tags": ["a"],
                    "role": "editor",
                    "title": "Dr",
                    "empty": None,
                    "description": "d1",
                },
                {"tags": ["b"], "role": "author", "title": "Dr", "description": "d2"},
                {"tags": ["a"], "role": "editor"},
            ],
            PropertyRules(
                default=PropertyStrategy.KEEP_FIRST,
                rules={"role": lambda values: "|".join(map(str, values))},
            ),
        )

        assert props == {
            "tags": ["a"],
            "role": "editor|author",
            "title": "Dr",
            "empty": None,
            "description": "d1 | d2",
        }
        assert {conflict.field for conflict in conflicts} == {
            "tags",
            "role",
            "description",
        }

    async def test_non_description_conflict_recorded(self) -> None:
        """Non-description conflicts are recorded."""
        props, conflicts = await merge_properties(
            [{"role": "a"}, {"role": "b"}],
            PropertyRules(default=PropertyStrategy.KEEP_LAST),
        )
        assert props["role"] == "b"
        assert len(conflicts) == 1
        assert conflicts[0].field == "role"
        assert conflicts[0].candidates == ["a", "b"]
        assert conflicts[0].resolved == "b"

    async def test_no_conflict_no_record(self) -> None:
        """Same value across sources is not a conflict."""
        props, conflicts = await merge_properties(
            [{"role": ["a"]}, {"role": ["a"]}],
            PropertyRules(rules={"role": lambda values: "unexpected"}),
        )
        assert props["role"] == ["a"]
        assert conflicts == []


class TestComputeMerge:
    """compute_merge behavior."""

    async def test_returns_new_id_when_no_existing(self) -> None:
        """Zero existing creates a new id."""
        mention = _mention(text="Ada")
        plan = await compute_merge(
            existing_entities=[],
            mentions=[mention],
            schema=_schema(),
        )
        assert isinstance(plan.survivor.id, UUID)
        assert plan.survivor.name == "Ada"
        assert mention.chunk_id in plan.survivor.source_chunk_ids

    async def test_job_id_replays_same_survivor_id(self) -> None:
        """Same job id replays the same new-entity id."""
        job_id = uuid4()
        chunk_id = uuid4()
        plan_a = await compute_merge(
            existing_entities=[],
            mentions=[_mention(text="Ada", chunk_id=chunk_id)],
            schema=_schema(),
            job_id=job_id,
        )
        plan_b = await compute_merge(
            existing_entities=[],
            mentions=[_mention(text="Ada", chunk_id=chunk_id)],
            schema=_schema(),
            job_id=job_id,
        )
        expected = uuid5(
            NAMESPACE_OID, f"CutoverJob:{job_id}:{plan_a.survivor.merge_key}"
        )
        assert plan_a.survivor.id == plan_b.survivor.id == expected

    @pytest.mark.parametrize(
        "job_id",
        [None, UUID("00000000-0000-0000-0000-00000000000a")],
        ids=["no-job", "job"],
    )
    async def test_keeps_id_when_one_existing(self, job_id: UUID | None) -> None:
        """One existing keeps its id, with or without a job id."""
        existing = _entity(name="Ada")
        mention = _mention(text="Ada")
        plan = await compute_merge(
            existing_entities=[existing],
            mentions=[mention],
            schema=_schema(),
            job_id=job_id,
        )
        assert plan.survivor.id == existing.id
        # created_at preserved
        assert plan.survivor.created_at == existing.created_at

    async def test_mention_properties_reach_the_survivor(self) -> None:
        """A fresh mention's schema-declared properties reach the survivor.

        Regression test: field_sources used to build a mention's row from
        only its text, so a property an extractor reported on the mention
        itself (not on any existing entity) was silently dropped before
        field-level merge ever saw it.
        """
        mention = _mention(text="Ada", properties={"role": "engineer"})
        plan = await compute_merge(
            existing_entities=[],
            mentions=[mention],
            schema=_schema(properties={"role": PropertySpec(type="string")}),
        )
        assert plan.survivor.properties["role"] == "engineer"

    async def test_a_property_called_name_never_replaces_the_surface_name(
        self,
    ) -> None:
        """The mention text is the name, whatever the mention holds."""
        mention = _mention(text="Ada", properties={"name": "Someone Else"})
        plan = await compute_merge(
            existing_entities=[], mentions=[mention], schema=_schema()
        )

        assert plan.survivor.name == "Ada"

    @pytest.mark.parametrize(
        ("existing_labels", "mention_labels"),
        [(["Person"], ["Organization"]), (["Person", "Organization"], [])],
        ids=["entity-and-mention", "two-entities"],
    )
    async def test_mismatched_labels_raise(
        self, existing_labels: list[str], mention_labels: list[str]
    ) -> None:
        """Mismatched labels raise ValueError."""
        existing = [_entity(label=label) for label in existing_labels]
        mentions = [_mention(label=label) for label in mention_labels]
        with pytest.raises(ValueError, match="share one label"):
            await compute_merge(
                existing_entities=existing, mentions=mentions, schema=_schema()
            )

    async def test_both_empty_raise(self) -> None:
        """Both empty raises."""
        with pytest.raises(ValueError, match="at least one"):
            await compute_merge(existing_entities=[], mentions=[], schema=_schema())

    @pytest.mark.parametrize(
        ("canonical_name", "other_name"),
        [("Ada", "Bob"), ("", "Ada")],
        ids=["named", "empty-name"],
    )
    async def test_merge_all_default_keeps_canonical_name(
        self, canonical_name: str, other_name: str
    ) -> None:
        """MERGE_ALL lists conflicting values but keeps the canonical name."""
        canonical = _entity(name=canonical_name, properties={"role": "a"})
        other = _entity(name=other_name, properties={"role": "b"})
        canonical.created_at = datetime(2020, 1, 1, tzinfo=UTC)
        other.created_at = datetime(2020, 1, 2, tzinfo=UTC)

        plan = await compute_merge(
            existing_entities=[other, canonical],
            mentions=[],
            schema=_schema(),
            rules=PropertyRules(default=PropertyStrategy.MERGE_ALL),
        )

        assert plan.survivor.name == canonical_name
        assert plan.survivor.properties["role"] == ["b", "a"]

    async def test_merge_count_at_least_one(self) -> None:
        """merge_count is at least 1 even with zero."""
        entity = _entity(name="Ada", merge_count=0)
        plan = await compute_merge(
            existing_entities=[entity], mentions=[], schema=_schema()
        )
        assert plan.survivor.merge_count == 1

    async def test_schema_completeness_affects_survivor(self) -> None:
        """Schema completeness influences survivor choice."""
        schema = _schema(
            properties={
                "a": PropertySpec(type="string"),
                "b": PropertySpec(type="string"),
                "c": PropertySpec(type="string"),
            }
        )
        e_full = _entity(name="Ada", properties={"a": "1", "b": "2", "c": "3"})
        e_partial = _entity(name="Ada", properties={"a": "1"})
        # e_full is more complete, should be survivor even if later
        e_full.created_at = datetime(2020, 1, 2, tzinfo=UTC)
        e_partial.created_at = datetime(2020, 1, 1, tzinfo=UTC)
        plan = await compute_merge(
            existing_entities=[e_partial, e_full],
            mentions=[],
            schema=schema,
        )
        assert plan.survivor.id == e_full.id

    async def test_new_source_chunk_ids_excludes_survivor_bases_own(self) -> None:
        """new_source_chunk_ids is this call's contribution, not the full union.

        apply_merge writes this atomically against whatever the survivor's
        node currently has, so it must not include the existing entity's own
        chunk ids -- those are already persisted and would be double-applied
        (harmlessly, since the DB union is idempotent, but the value should
        still reflect only what is new).
        """
        existing_cid = uuid4()
        new_cid = uuid4()
        existing = _entity(name="Ada", source_chunk_ids=[existing_cid])
        mention = _mention(text="Ada", chunk_id=new_cid)
        plan = await compute_merge(
            existing_entities=[existing], mentions=[mention], schema=_schema()
        )
        assert plan.new_source_chunk_ids == [new_cid]
        assert existing_cid not in plan.new_source_chunk_ids
        # The survivor's own field still reports the full union, for reporting.
        assert plan.survivor.source_chunk_ids == [existing_cid, new_cid]

    async def test_merge_count_delta_is_the_new_contribution_only(self) -> None:
        """merge_count_delta is what this call adds, not the resulting total."""
        existing = _entity(name="Ada", merge_count=5)
        plan = await compute_merge(
            existing_entities=[existing],
            mentions=[_mention(text="Ada"), _mention(text="Ada")],
            schema=_schema(),
        )
        assert plan.merge_count_delta == 2
        # The survivor's own field still reports the full total, for reporting.
        assert plan.survivor.merge_count == 7


class TestPersistedIds:
    """Ids written to the graph, so a new release must compute the same ones."""

    @pytest.mark.parametrize(
        ("derive", "expected"),
        [
            (
                lambda a, b: relation_id(a, b, "KNOWS"),
                "9e4d1507-a96f-5c85-b31a-f1d7f44047e1",
            ),
            (mentioned_in_id, "6d81ae2d-64dd-555f-b6d6-cf353d27f643"),
            (next_chunk_id, "66dc37a5-e06f-52c1-9b3c-1345c9254795"),
            (
                lambda a, b: part_edge_id(a, b, "v1"),
                "f2995368-a754-5e8c-97f2-5221db9a92df",
            ),
        ],
        ids=["relation", "mentioned-in", "next-chunk", "part-edge"],
    )
    def test_id_of_a_known_input(
        self, derive: Callable[[UUID, UUID], UUID], expected: str
    ) -> None:
        """The same input gives the id that stored graphs already hold."""
        assert derive(UUID(int=1), UUID(int=2)) == UUID(expected)


class TestRelationId:
    """relation_id deterministic ids.

    Regression coverage for concurrent ingestion of the same domain
    relation triple: two callers that both miss the existing-relation
    lookup must compute the same id here, or their upserts create two
    parallel edges instead of converging on one (see relation_id_constraint_query,
    which only enforces uniqueness of id within a type, not of the triple).
    """

    def test_different_triples_differ(self) -> None:
        """Another type or a swapped direction gives another id."""
        s, t = uuid4(), uuid4()
        assert relation_id(s, t, "KNOWS") != relation_id(s, t, "WORKS_AT")
        assert relation_id(s, t, "KNOWS") != relation_id(t, s, "KNOWS")


class TestMentionedInId:
    """mentioned_in_id deterministic ids."""

    def test_id_identifies_the_ordered_pair(self) -> None:
        """The same pair gives the same id and any other pair another."""
        c1, c2 = uuid4(), uuid4()
        e1, e2 = uuid4(), uuid4()
        assert mentioned_in_id(c1, e1) == mentioned_in_id(c1, e1)
        assert mentioned_in_id(c1, e1) != mentioned_in_id(c1, e2)
        assert mentioned_in_id(c1, e1) != mentioned_in_id(c2, e1)
        assert mentioned_in_id(c1, e1) != mentioned_in_id(e2, c1)


class TestPartEdgeId:
    """part_edge_id versioned deterministic ids."""

    def test_distinct_versions_differ(self) -> None:
        """Each document version gets a separate relationship id."""
        d, c = uuid4(), uuid4()
        assert part_edge_id(d, c, "v1") != part_edge_id(d, c, "v2")


class TestApplyMerge:
    """A pending job must be able to defer writes before it changes the graph."""

    async def test_job_write_without_a_deferral_list_is_rejected(self) -> None:
        """A job's merge must have a list to hold writes over committed rows."""
        store = AsyncMock()
        plan = await compute_merge(
            existing_entities=[],
            mentions=[_mention(text="Acme", label="Vendor")],
            schema=_schema(label="Vendor"),
        )
        with pytest.raises(ValueError, match="deferred"):
            await apply_merge(
                plan,
                graph_store=store,
                schema=_schema(label="Vendor"),
                pending_job_id=str(uuid4()),
            )
        store.run_in_transaction.assert_not_awaited()
