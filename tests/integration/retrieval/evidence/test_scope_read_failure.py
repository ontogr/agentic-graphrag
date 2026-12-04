"""Integration tests for a failed document-scope read in the evidence calls.

Each evidence call reads the document scope before it checks its own results.
A failed read must come back as that call's failed result, not as a raised error.
"""

from collections.abc import Mapping
from typing import Any
from uuid import uuid4

import pytest

from agrag.common.data_models.evidence import EvidenceSearchMode
from agrag.common.data_models.navigation import NavigationRelation
from agrag.cypher.stored_schema import read_stored_schema_query
from agrag.evidence import (
    check_citations,
    entity_search,
    explore_relationships,
    fetch_evidence,
    navigate_document_tree,
    search_evidence,
    search_themes,
)
from tests.integration.retrieval.evidence._corpus import BagOfWordsEmbedder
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

    async def execute_read(
        query: str,
        parameters: Mapping[str, Any] | None = None,
        *,
        timeout: float | None = None,
    ) -> list[dict[str, Any]]:
        if parameters and ("exact_ids" in parameters or "prefixes" in parameters):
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


class TestScopeReadFailure:
    """A failed scope read gives each evidence call its failed result."""

    async def test_search_returns_failed_status(
        self, failing_scope_read: tuple[EvidenceEnv, str]
    ) -> None:
        """Search reports a failed status instead of raising."""
        env, _ = failing_scope_read

        result = await search_evidence(
            env.store,
            BagOfWordsEmbedder(),
            _QUERY,
            scope=frozenset({env.keep}),
        )

        assert result.status == "failed"
        assert result.hits == []

    async def test_entity_search_returns_failed_status(
        self, failing_scope_read: tuple[EvidenceEnv, str]
    ) -> None:
        """Entity search reports a failed status instead of raising."""
        env, _ = failing_scope_read

        result = await entity_search(
            env.store,
            BagOfWordsEmbedder(),
            _QUERY,
            scope=frozenset({env.keep}),
        )

        assert result.status == "failed"

    async def test_themes_returns_failed_status(
        self, failing_scope_read: tuple[EvidenceEnv, str]
    ) -> None:
        """Theme search reports a failed status instead of raising."""
        env, _ = failing_scope_read

        result = await search_themes(
            env.store,
            BagOfWordsEmbedder(),
            _QUERY,
            scope=frozenset({env.keep}),
        )

        assert result.status == "failed"

    async def test_fetch_returns_failed_outcome_per_id(
        self, failing_scope_read: tuple[EvidenceEnv, str]
    ) -> None:
        """Fetch reports a failed outcome for each requested id."""
        env, evidence_id = failing_scope_read

        result = await fetch_evidence(
            env.store, [evidence_id], scope=frozenset({env.keep})
        )

        assert [outcome.status for outcome in result.outcomes] == ["failed"]

    async def test_navigation_returns_failed_status(
        self, failing_scope_read: tuple[EvidenceEnv, str]
    ) -> None:
        """Navigation reports a failed status instead of raising."""
        env, evidence_id = failing_scope_read

        result = await navigate_document_tree(
            env.store,
            evidence_id,
            NavigationRelation.NEXT,
            scope=frozenset({env.keep}),
        )

        assert result.status == "failed"

    async def test_explore_returns_failed_status(
        self, failing_scope_read: tuple[EvidenceEnv, str]
    ) -> None:
        """Relationship exploration reports a failed status instead of raising."""
        env, _ = failing_scope_read

        result = await explore_relationships(
            env.store, str(uuid4()), scope=frozenset({env.keep})
        )

        assert result.status == "failed"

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

    async def test_entity_search_returns_failed_status(
        self, failing_schema_read: EvidenceEnv
    ) -> None:
        """Entity search reports a failed status instead of raising."""
        env = failing_schema_read

        result = await entity_search(
            env.store,
            BagOfWordsEmbedder(),
            _QUERY,
            scope=frozenset({env.keep}),
        )

        assert result.status == "failed"

    async def test_themes_returns_failed_status(
        self, failing_schema_read: EvidenceEnv
    ) -> None:
        """Theme search reports a failed status instead of raising."""
        env = failing_schema_read

        result = await search_themes(
            env.store,
            BagOfWordsEmbedder(),
            _QUERY,
            scope=frozenset({env.keep}),
        )

        assert result.status == "failed"

    async def test_explore_returns_failed_status(
        self, failing_schema_read: EvidenceEnv
    ) -> None:
        """Relationship exploration reports a failed status instead of raising."""
        env = failing_schema_read

        result = await explore_relationships(
            env.store, str(uuid4()), scope=frozenset({env.keep})
        )

        assert result.status == "failed"
