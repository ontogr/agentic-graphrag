"""Integration tests for a failed document-scope read in the evidence calls.

Each evidence call reads the document scope before it checks its own results.
A failed read must come back as that call's failed result, not as a raised error.
"""

from collections.abc import Awaitable, Callable, Mapping
from typing import Any
from uuid import uuid4

import pytest

from agrag.common.data_models.discovery import DiscoveryRoute
from agrag.common.data_models.evidence import EvidenceSearchMode
from agrag.common.data_models.expansion import RecordKey, RecordKind
from agrag.common.data_models.navigation import NavigationRelation
from agrag.cypher.documents import document_scope_query
from agrag.cypher.stored_schema import read_stored_schema_query
from agrag.evidence import (
    check_citations,
    discover,
    expand_many,
    fetch_evidence,
    search_evidence,
    search_themes,
)
from agrag.evidence.navigate import navigate_document_tree
from agrag.graphdb.base import GraphStore
from tests.integration.retrieval.evidence._corpus import (
    KEEP_TEXT,
    BagOfWordsEmbedder,
    span_evidence_id,
)
from tests.integration.retrieval.evidence.conftest import EvidenceEnv


_QUERY = "do you keep and upload my activity to your database"


@pytest.fixture
async def failing_scope_read(
    evidence_env: EvidenceEnv, monkeypatch: pytest.MonkeyPatch
) -> tuple[EvidenceEnv, str]:
    """Return the env and a visible evidence id, then fail every scope read.

    The id is found before the patch, so each call below starts with a valid id.
    """
    store = evidence_env.store
    found = await search_evidence(
        store,
        BagOfWordsEmbedder(),
        _QUERY,
        mode=EvidenceSearchMode.LEXICAL,
        scope=frozenset({evidence_env.keep}),
    )
    original_execute_read = store.execute_read
    scope_query = document_scope_query()

    async def execute_read(
        query: str,
        parameters: Mapping[str, Any] | None = None,
        *,
        timeout: float | None = None,
    ) -> list[dict[str, Any]]:
        if query == scope_query:
            raise TimeoutError("scope read timed out at 10.0.0.12")
        return await original_execute_read(query, parameters, timeout=timeout)

    monkeypatch.setattr(store, "execute_read", execute_read)
    return evidence_env, found.hits[0].evidence_id


@pytest.fixture
async def failing_schema_read(
    evidence_env: EvidenceEnv, monkeypatch: pytest.MonkeyPatch
) -> EvidenceEnv:
    """Return the env, then fail every stored-schema read."""
    store = evidence_env.store
    original_execute_read = store.execute_read
    schema_query = read_stored_schema_query()

    async def execute_read(
        query: str,
        parameters: Mapping[str, Any] | None = None,
        *,
        timeout: float | None = None,
    ) -> list[dict[str, Any]]:
        if query == schema_query:
            raise TimeoutError("schema read timed out at 10.0.0.12")
        return await original_execute_read(query, parameters, timeout=timeout)

    monkeypatch.setattr(store, "execute_read", execute_read)
    return evidence_env


_Call = Callable[[GraphStore, str], Awaitable[Any]]


def _search(store: GraphStore, key: str) -> Awaitable[Any]:
    return search_evidence(store, BagOfWordsEmbedder(), _QUERY, scope=frozenset({key}))


async def _entities(store: GraphStore, key: str) -> Any:
    result = await discover(
        store,
        BagOfWordsEmbedder(),
        _QUERY,
        scope=frozenset({key}),
        routes=(DiscoveryRoute.ENTITIES,),
    )
    return result.entities


def _themes(store: GraphStore, key: str) -> Awaitable[Any]:
    return search_themes(store, BagOfWordsEmbedder(), _QUERY, scope=frozenset({key}))


async def _expand(store: GraphStore, key: str) -> Any:
    [expansion] = await expand_many(
        store,
        [RecordKey(kind=RecordKind.ENTITY, id=str(uuid4()))],
        scope=frozenset({key}),
    )
    return expansion


def _navigate(store: GraphStore, key: str) -> Awaitable[Any]:
    # A well-formed id, so only the scope read can fail the call.
    evidence_id = span_evidence_id(key, KEEP_TEXT, 0, 10)
    return navigate_document_tree(
        store, evidence_id, NavigationRelation.NEXT, scope=frozenset({key})
    )


class TestScopeReadFailure:
    """A failed scope read gives each evidence call its failed result."""

    @pytest.mark.parametrize(
        "call",
        [_search, _entities, _themes, _expand, _navigate],
        ids=["search", "entities", "themes", "expand", "navigate"],
    )
    async def test_call_returns_failed_status(
        self, failing_scope_read: tuple[EvidenceEnv, str], call: _Call
    ) -> None:
        """The call reports a failed status instead of raising."""
        env, _ = failing_scope_read

        result = await call(env.store, env.keep)

        assert result.status == "failed"
        assert "10.0.0.12" not in result.model_dump_json()

    async def test_fetch_returns_failed_outcome_per_id(
        self, failing_scope_read: tuple[EvidenceEnv, str]
    ) -> None:
        """Fetch reports a failed outcome for each requested id."""
        env, evidence_id = failing_scope_read

        result = await fetch_evidence(
            env.store, [evidence_id], scope=frozenset({env.keep})
        )

        assert [outcome.status for outcome in result.outcomes] == ["failed"]

    async def test_citation_check_returns_failed_verdicts(
        self, failing_scope_read: tuple[EvidenceEnv, str]
    ) -> None:
        """A citation check reports a failed verdict for each cited id."""
        env, evidence_id = failing_scope_read

        result = await check_citations(
            env.store, [evidence_id], [evidence_id], scope=frozenset({env.keep})
        )

        assert [check.verdict for check in result.checks] == ["failed"]


class TestStoredSchemaReadFailure:
    """A failed stored-schema read gives the schema-dependent calls a failed result."""

    @pytest.mark.parametrize(
        "call",
        [_entities, _themes, _expand],
        ids=["entities", "themes", "expand"],
    )
    async def test_call_returns_failed_status(
        self, failing_schema_read: EvidenceEnv, call: _Call
    ) -> None:
        """The call reports a failed status instead of raising."""
        env = failing_schema_read

        result = await call(env.store, env.keep)

        assert result.status == "failed"
        assert "10.0.0.12" not in result.model_dump_json()
