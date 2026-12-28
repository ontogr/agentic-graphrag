"""Tests for non-destructive entity-resolution rebuild."""

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from agrag.common.data_models.entity import Entity
from agrag.common.data_models.graph_record import UpsertFailure, UpsertResult
from agrag.common.data_models.graph_schema import EntityType, GraphSchema
from agrag.ingestion.resolved_entities import (
    Component,
    MatchDecision,
    compute_resolved_entity,
    deactivate_match_and_rebuild,
    write_matches_and_rebuild,
)


def _schema() -> GraphSchema:
    """Build a minimal entity schema."""
    return GraphSchema(
        name="test",
        version="1",
        entities=[EntityType(label="Person", description="", properties={})],
        relations=[],
    )


def _entity(name: str, entity_id=None) -> Entity:
    """Build a persisted test entity."""
    return Entity(
        id=entity_id or uuid4(),
        created_at=datetime.now(UTC),
        label="Person",
        name=name,
    )


class TestComputeResolvedEntity:
    """Pure resolved-entity rebuild."""

    async def test_is_order_independent(self) -> None:
        """Member order does not affect cluster identity or membership."""
        first, second = _entity("Ada"), _entity("Ada Lovelace")
        forward = await compute_resolved_entity([first, second], _schema())
        reverse = await compute_resolved_entity([second, first], _schema())
        assert forward.id == reverse.id
        assert forward.member_ids == reverse.member_ids

    async def test_rejects_singleton_membership(self) -> None:
        """A resolved cluster must have at least two members."""
        with pytest.raises(ValueError, match="at least two"):
            await compute_resolved_entity([_entity("Ada")], _schema())


def _store(
    *,
    node_result: UpsertResult | None = None,
    relation_result: UpsertResult | None = None,
) -> SimpleNamespace:
    """Build a transaction-capable graph-store test double."""
    transaction = SimpleNamespace(
        execute_read=AsyncMock(return_value=[]),
        execute_write=AsyncMock(return_value=[{"id": "match"}]),
        upsert_nodes=AsyncMock(return_value=node_result),
        upsert_relations=AsyncMock(return_value=relation_result),
    )

    async def run_in_transaction(work):
        return await work(transaction)

    return SimpleNamespace(
        run_in_transaction=run_in_transaction,
        current_transaction=transaction,
        register_relation_types=AsyncMock(),
    )


class TestWriteMatchesAndRebuild:
    """Match rebuild uses one atomic graph transaction."""

    async def test_raises_when_a_bulk_write_reports_failure(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A failed membership write prevents a partial rebuild result."""
        first, second = _entity("Ada"), _entity("Ada Lovelace")
        _use_components(monkeypatch, [_component(first, [first, second])])
        store = _store(
            node_result=UpsertResult(written=1),
            relation_result=UpsertResult(
                written=1,
                failures=[
                    UpsertFailure(
                        id="failed", error_type="WriteError", error_message="failed"
                    )
                ],
            ),
        )
        decision = MatchDecision(
            entity_a_id=first.id,
            entity_b_id=second.id,
            comparator="fuzzy_fast_path",
            decided_at=datetime.now(UTC),
        )

        with pytest.raises(RuntimeError, match="failed"):
            await write_matches_and_rebuild(
                [decision], graph_store=store, schema=_schema(), members=[first, second]
            )


def _component(seed: Entity, members: list[Entity]) -> Component:
    """Build one active component as the walk returns it."""
    return Component(
        members={
            str(member.id): {
                "id": str(member.id),
                "merge_key": f"Person:{member.name}",
                "name": member.name,
            }
            for member in members
        },
        seeds=[str(seed.id)],
    )


def _use_components(
    monkeypatch: pytest.MonkeyPatch, components: list[Component]
) -> None:
    """Make the component walk return fixed components, whatever the seeds are."""
    monkeypatch.setattr(
        "agrag.ingestion.resolved_entities.fetch_active_component_members",
        AsyncMock(return_value=components),
    )


class TestDeactivateMatch:
    """Match corrections report stale resolved entities for vector cleanup."""

    async def test_raises_when_match_does_not_exist(self) -> None:
        """Deactivating an unknown match id fails fast."""
        store = _store()

        with pytest.raises(ValueError, match="does not exist"):
            await deactivate_match_and_rebuild(
                uuid4(), graph_store=store, schema=_schema()
            )


class TestDecisionsByComponent:
    """Resolution evidence maps to the raw components it changes."""

    async def test_rejects_decisions_outside_the_component(self) -> None:
        """A write cannot create a match to a member it did not rebuild."""
        first, second, outside = (
            _entity("Ada"),
            _entity("Ada Lovelace"),
            _entity("Grace"),
        )
        store = _store()
        decision = MatchDecision(
            entity_a_id=first.id,
            entity_b_id=outside.id,
            comparator="fuzzy_fast_path",
            decided_at=datetime.now(UTC),
        )

        with pytest.raises(ValueError, match="supplied component"):
            await write_matches_and_rebuild(
                [decision], graph_store=store, schema=_schema(), members=[first, second]
            )
