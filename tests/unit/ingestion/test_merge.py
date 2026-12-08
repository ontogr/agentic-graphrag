"""Tests for entity merge planning in agrag.ingestion.merge.

Covers canonical-name selection, per-property resolution strategies and
rules, description joining, property merging, and full merge-plan computation.
"""

from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any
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
    _resolve_property,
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

    def test_picks_fewest_missing_fields(self) -> None:
        """Most schema-complete entity wins."""
        schema_type = EntityType(
            label="Person",
            description="x",
            properties={
                "a": PropertySpec(type="string"),
                "b": PropertySpec(type="string"),
                "c": PropertySpec(type="string"),
            },
        )
        # e1 missing 2, e2 missing 1, e3 missing 0
        e1 = _entity(name="e1", properties={"a": "1"})
        e2 = _entity(name="e2", properties={"a": "1", "b": "2"})
        e3 = _entity(name="e3", properties={"a": "1", "b": "2", "c": "3"})
        survivor, rest = select_canonical([e1, e2, e3], schema_type)
        assert survivor.id == e3.id
        assert {r.id for r in rest} == {e1.id, e2.id}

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


class TestResolveProperty:
    """_resolve_property strategies."""

    def test_returns_single_distinct_no_conflict(self) -> None:
        """One distinct value is not a conflict."""
        value, conflicted = _resolve_property("title", ["a", "a", "a"], PropertyRules())
        assert value == "a"
        assert conflicted is False

    def test_returns_none_when_no_candidates(self) -> None:
        """Empty candidates returns None without conflict."""
        value, conflicted = _resolve_property("title", [], PropertyRules())
        assert value is None
        assert conflicted is False

    def test_dedupes_and_preserves_order(self) -> None:
        """Duplicate candidates are deduplicated before resolution."""
        rules = PropertyRules(default=PropertyStrategy.KEEP_FIRST)
        value, conflicted = _resolve_property("x", ["b", "a", "b", "a"], rules)
        # distinct is ["b", "a"] -> keep_first picks "b"
        assert value == "b"
        assert conflicted is True

    def test_keep_last_strategy_picks_the_last_distinct_value(self) -> None:
        """KEEP_LAST picks the last distinct."""
        rules = PropertyRules(default=PropertyStrategy.KEEP_LAST)
        value, conflicted = _resolve_property("f", ["first", "second"], rules)
        assert value == "second"
        assert conflicted is True

    def test_custom_rule_overrides_default(self) -> None:
        """Per-field custom rule is used instead of default."""

        def _upper(vals: list[object]) -> object:
            return "|".join(str(v).upper() for v in vals)

        rules = PropertyRules(rules={"f": _upper}, default=PropertyStrategy.KEEP_FIRST)
        value, conflicted = _resolve_property("f", ["a", "b"], rules)
        assert value == "A|B"
        assert conflicted is True

    def test_custom_rule_not_called_for_single_distinct(self) -> None:
        """Custom rule is not invoked when there is no conflict."""

        def _fail(vals: list[object]) -> object:
            raise AssertionError("should not be called")

        rules = PropertyRules(rules={"f": _fail})
        value, conflicted = _resolve_property("f", ["only", "only"], rules)
        assert value == "only"
        assert conflicted is False

    def test_list_valued_candidates_do_not_raise(self) -> None:
        """A list-valued candidate does not crash the hashable-only dedup path.

        Regression test: dict.fromkeys(candidates) raises TypeError for
        unhashable values such as a list, aborting the merge instead of
        resolving the field.
        """
        rules = PropertyRules(default=PropertyStrategy.KEEP_FIRST)
        value, conflicted = _resolve_property("tags", [["a", "b"], ["c"]], rules)
        assert value == ["a", "b"]
        assert conflicted is True

    def test_list_valued_duplicate_candidates_deduped_by_equality(self) -> None:
        """Equal list candidates collapse to one, not raise or duplicate."""
        rules = PropertyRules(default=PropertyStrategy.KEEP_FIRST)
        value, conflicted = _resolve_property("tags", [["a"], ["a"]], rules)
        assert value == ["a"]
        assert conflicted is False


class TestResolveDescription:
    """resolve_description joins description parts."""

    @pytest.mark.parametrize(
        ("candidates", "expected", "conflicted"),
        [
            (["A | B", "A"], "A | B", True),
            (["A | A | B"], "A | B", False),
            (["a" * 1995, "b" * 10], "a" * 1995, True),
            (["x" * 2500, "y"], "x" * 2000, True),
        ],
        ids=[
            "repeat-across-merges",
            "repeat-within-one-candidate",
            "later-part-over-the-cap",
            "first-part-over-the-cap",
        ],
    )
    async def test_joins_parts_without_repeats_within_the_cap(
        self, candidates: list[str], expected: str, conflicted: bool
    ) -> None:
        """Repeats collapse in order and later parts that do not fit are left out."""
        value, was_conflicted = await resolve_description(candidates)
        assert value == expected
        assert was_conflicted is conflicted

    async def test_empty_candidates_return_none(self) -> None:
        """No candidates resolves to None without a conflict."""
        assert await resolve_description([]) == (None, False)


class TestMergeProperties:
    """merge_properties with description and non-description fields."""

    async def test_description_field_joins_its_parts(self) -> None:
        """Description field is resolved by joining its parts."""
        props, conflicts = await merge_properties(
            [{"description": "d1 | d2"}, {"description": "d1"}],
            PropertyRules(),
        )
        assert props["description"] == "d1 | d2"
        assert len(conflicts) == 1
        assert conflicts[0].field == "description"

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
            [{"role": "a"}, {"role": "a"}],
            PropertyRules(),
        )
        assert props["role"] == "a"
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
        plan_a = await compute_merge(
            existing_entities=[],
            mentions=[_mention(text="Ada")],
            schema=_schema(),
            job_id=job_id,
        )
        plan_b = await compute_merge(
            existing_entities=[],
            mentions=[_mention(text="Ada")],
            schema=_schema(),
            job_id=job_id,
        )
        expected = uuid5(
            NAMESPACE_OID, f"CutoverJob:{job_id}:{plan_a.survivor.merge_key}"
        )
        assert plan_a.survivor.id == plan_b.survivor.id == expected

    async def test_different_job_ids_mint_different_ids(self) -> None:
        """Different job ids mint different new-entity ids."""
        plan_a = await compute_merge(
            existing_entities=[],
            mentions=[_mention(text="Ada")],
            schema=_schema(),
            job_id=uuid4(),
        )
        plan_b = await compute_merge(
            existing_entities=[],
            mentions=[_mention(text="Ada")],
            schema=_schema(),
            job_id=uuid4(),
        )
        assert plan_a.survivor.id != plan_b.survivor.id

    async def test_job_id_keeps_existing_id(self) -> None:
        """A job id never overrides an existing entity's id."""
        existing = _entity(name="Ada")
        plan = await compute_merge(
            existing_entities=[existing],
            mentions=[_mention(text="Ada")],
            schema=_schema(),
            job_id=uuid4(),
        )
        assert plan.survivor.id == existing.id

    async def test_keeps_id_when_one_existing(self) -> None:
        """One existing keeps its id."""
        existing = _entity(name="Ada")
        mention = _mention(text="Ada")
        plan = await compute_merge(
            existing_entities=[existing],
            mentions=[mention],
            schema=_schema(),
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

    async def test_mismatched_labels_raise(self) -> None:
        """Mismatched labels raise ValueError."""
        entity = _entity(label="Person", name="Ada")
        mention = _mention(label="Organization", text="Ada")
        with pytest.raises(ValueError, match="share one label"):
            await compute_merge(
                existing_entities=[entity], mentions=[mention], schema=_schema()
            )

    async def test_existing_mismatched_labels_raise(self) -> None:
        """Two existing with different labels raise."""
        e1 = _entity(label="Person", name="Ada")
        e2 = _entity(label="Organization", name="Ada")
        with pytest.raises(ValueError, match="share one label"):
            await compute_merge(
                existing_entities=[e1, e2], mentions=[], schema=_schema()
            )

    async def test_both_empty_raise(self) -> None:
        """Both empty raises."""
        with pytest.raises(ValueError, match="at least one"):
            await compute_merge(existing_entities=[], mentions=[], schema=_schema())

    async def test_merge_all_default_keeps_canonical_name(self) -> None:
        """MERGE_ALL as default still resolves the name to the canonical name."""
        e1 = _entity(name="Ada")
        e2 = _entity(name="Bob")
        e1.created_at = datetime(2020, 1, 1, tzinfo=UTC)
        e2.created_at = datetime(2020, 1, 2, tzinfo=UTC)
        plan = await compute_merge(
            existing_entities=[e2, e1],
            mentions=[],
            schema=_schema(),
            rules=PropertyRules(default=PropertyStrategy.MERGE_ALL),
        )
        assert plan.survivor.name == "Ada"

    async def test_merge_all_default_keeps_empty_canonical_name(self) -> None:
        """MERGE_ALL preserves an explicitly empty canonical name."""
        canonical = _entity(name="")
        other = _entity(name="Ada")
        canonical.created_at = datetime(2020, 1, 1, tzinfo=UTC)
        other.created_at = datetime(2020, 1, 2, tzinfo=UTC)

        plan = await compute_merge(
            existing_entities=[other, canonical],
            mentions=[],
            schema=_schema(),
            rules=PropertyRules(default=PropertyStrategy.MERGE_ALL),
        )

        assert plan.survivor.name == ""

    async def test_merge_count_at_least_one(self) -> None:
        """merge_count is at least 1 even with zero."""
        entity = _entity(name="Ada", merge_count=0)
        plan = await compute_merge(
            existing_entities=[entity], mentions=[], schema=_schema()
        )
        assert plan.survivor.merge_count == 1

    async def test_source_chunk_ids_accumulation(self) -> None:
        """source_chunk_ids merges the existing entity's ids and mentions."""
        c1, c3 = uuid4(), uuid4()
        e1 = _entity(name="Ada", source_chunk_ids=[c1], merge_count=1)
        mention = _mention(text="Ada", chunk_id=c3)
        plan = await compute_merge(
            existing_entities=[e1], mentions=[mention], schema=_schema()
        )
        assert plan.survivor.source_chunk_ids == [c1, c3]

    async def test_merge_all_property(self) -> None:
        """MERGE_ALL returns list for conflicting property."""
        e1 = _entity(name="Ada", properties={"role": "a"})
        e2 = _entity(name="Ada", properties={"role": "b"})
        plan = await compute_merge(
            existing_entities=[e1, e2],
            mentions=[],
            schema=_schema(),
            rules=PropertyRules(default=PropertyStrategy.MERGE_ALL),
        )
        assert plan.survivor.properties["role"] == ["a", "b"]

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

    async def test_accepted_merge_keys_includes_every_accepted_name(self) -> None:
        """accepted_merge_keys covers every name this merge folded in.

        Regression test: apply_merge only wrote an alias for the survivor's
        own chosen name. When resolution joins two different names (for
        example "Bob" and "Robert" fuzzy/LLM-matched into one group), a
        later mention of the non-canonical name found no alias and created
        a duplicate entity instead of resolving back to the same one.
        """
        mention = _mention(text="Bob")
        plan = await compute_merge(
            existing_entities=[],
            mentions=[_mention(text="Robert"), mention],
            schema=_schema(),
        )
        assert "Person:robert" in plan.accepted_merge_keys
        assert "Person:bob" in plan.accepted_merge_keys

    async def test_accepted_merge_keys_includes_every_existing_name(self) -> None:
        """Every existing entity's own name is also an accepted key."""
        e1 = _entity(name="Ada")
        e2 = _entity(name="Ada Lovelace")
        plan = await compute_merge(
            existing_entities=[e1, e2], mentions=[], schema=_schema()
        )
        assert e1.merge_key in plan.accepted_merge_keys
        assert e2.merge_key in plan.accepted_merge_keys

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
        assert existing_cid in plan.survivor.source_chunk_ids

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


class TestRelationId:
    """relation_id deterministic ids.

    Regression coverage for concurrent ingestion of the same domain
    relation triple: two callers that both miss the existing-relation
    lookup must compute the same id here, or their upserts create two
    parallel edges instead of converging on one (see relation_id_constraint_query,
    which only enforces uniqueness of id within a type, not of the triple).
    """

    def test_same_triple_returns_same_id(self) -> None:
        """Same triple returns same id, matching what a concurrent miss needs."""
        s, t = uuid4(), uuid4()
        assert relation_id(s, t, "KNOWS") == relation_id(s, t, "KNOWS")

    def test_different_types_differ(self) -> None:
        """Same endpoints, different type, differs."""
        s, t = uuid4(), uuid4()
        assert relation_id(s, t, "KNOWS") != relation_id(s, t, "WORKS_AT")

    def test_direction_matters(self) -> None:
        """Swapped source/target differs, since the relation is directed."""
        s, t = uuid4(), uuid4()
        assert relation_id(s, t, "KNOWS") != relation_id(t, s, "KNOWS")


class TestMentionedInId:
    """mentioned_in_id deterministic ids."""

    def test_same_pair_returns_same_id(self) -> None:
        """Same pair returns same id."""
        c, e = uuid4(), uuid4()
        assert mentioned_in_id(c, e) == mentioned_in_id(c, e)

    def test_different_pairs(self) -> None:
        """Different pairs produce different ids."""
        c1, c2 = uuid4(), uuid4()
        e1, e2 = uuid4(), uuid4()
        assert mentioned_in_id(c1, e1) != mentioned_in_id(c1, e2)
        assert mentioned_in_id(c1, e1) != mentioned_in_id(c2, e1)
        assert mentioned_in_id(c1, e1) != mentioned_in_id(e2, c1)


class TestNextChunkId:
    """next_chunk_id deterministic ids."""

    def test_same_ordered_pair_returns_same_id(self) -> None:
        """Same ordered pair always returns the same id."""
        a, b = uuid4(), uuid4()
        assert next_chunk_id(a, b) == next_chunk_id(a, b)


class TestPartEdgeId:
    """part_edge_id versioned deterministic ids."""

    def test_deterministic_for_same_version(self) -> None:
        """Same triple always returns the same id."""
        d, c = uuid4(), uuid4()
        assert part_edge_id(d, c, "v1") == part_edge_id(d, c, "v1")

    def test_distinct_versions_differ(self) -> None:
        """Each document version gets a separate relationship id."""
        d, c = uuid4(), uuid4()
        assert part_edge_id(d, c, "v1") != part_edge_id(d, c, "v2")


class _WriteRecordingStore:
    """Runs merge writes in memory and records each write query text."""

    def __init__(self) -> None:
        """Create a store with no recorded writes."""
        self.write_queries: list[str] = []

    def node_write_extra_set(self) -> str:
        """Add no clauses to the survivor write."""
        return ""

    async def run_in_transaction(self, work: Callable[[Any], Awaitable[Any]]) -> Any:
        """Run the transactional work against this store."""
        return await work(self)

    async def execute_write(
        self, query: str, parameters: dict[str, Any] | None = None
    ) -> list[dict[str, Any]]:
        """Record the write query and report no rows back."""
        del parameters
        self.write_queries.append(query)
        return []


def _hierarchy_schema() -> GraphSchema:
    """Build a schema where Vendor is a child type of Organization."""
    return GraphSchema(
        name="test",
        version="1",
        entities=[
            EntityType(label="Organization", description="test"),
            EntityType(label="Vendor", description="test", parents=["Organization"]),
        ],
        relations=[],
    )


class TestApplyMerge:
    """apply_merge stores a survivor with its schema ancestor labels."""

    async def test_child_survivor_is_stored_with_ancestor_labels(self) -> None:
        """A Vendor survivor carries Organization as a stored label."""
        store = _WriteRecordingStore()
        plan = await compute_merge(
            existing_entities=[],
            mentions=[_mention(text="Acme", label="Vendor")],
            schema=_hierarchy_schema(),
        )
        await apply_merge(plan, graph_store=store, schema=_hierarchy_schema())
        assert any(
            "SET n:Vendor:Organization " in query for query in store.write_queries
        )

    async def test_undeclared_label_is_stored_alone(self) -> None:
        """A label the schema does not declare is stored without ancestors."""
        store = _WriteRecordingStore()
        plan = await compute_merge(
            existing_entities=[],
            mentions=[_mention(text="Acme", label="Ghost")],
            schema=_hierarchy_schema(),
        )
        await apply_merge(plan, graph_store=store, schema=_hierarchy_schema())
        assert any("SET n:Ghost " in query for query in store.write_queries)

    async def test_job_write_without_a_deferral_list_is_rejected(self) -> None:
        """A job's merge must have a list to hold writes over committed rows."""
        store = _WriteRecordingStore()
        plan = await compute_merge(
            existing_entities=[],
            mentions=[_mention(text="Acme", label="Vendor")],
            schema=_hierarchy_schema(),
        )
        with pytest.raises(ValueError, match="deferred"):
            await apply_merge(
                plan,
                graph_store=store,
                schema=_hierarchy_schema(),
                pending_job_id=str(uuid4()),
            )
        assert store.write_queries == []
