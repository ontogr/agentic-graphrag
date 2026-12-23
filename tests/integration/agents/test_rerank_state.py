"""Integration tests for the agent run state under failures that keep every hit.

A slow or crashed reranker, or a failed run-status read, must not mark an agent
run as a partial retrieval, because the hit set is complete.
"""

import asyncio
import json
from collections.abc import Mapping, Sequence
from typing import Any
from uuid import uuid4

import pytest
from langchain_core.tools import BaseTool

from agrag.agents.middleware import RunState
from agrag.agents.tools.core import make_core_tools
from agrag.chunking import Chunker
from agrag.common.data_models.graph_schema import GraphSchema
from agrag.cypher.document_runs import runs_progress_query
from agrag.decisions import DecisionTraces
from agrag.evidence.rerank import Reranker
from agrag.graphdb.base import GraphStore
from agrag.history import ConversationHistory
from agrag.ingestion.graph import Graph
from agrag.ingestion.settings import ExtractionSettings
from agrag.retrieval.settings import RetrievalSettings
from tests.integration._backend import await_indexes, build_test_store
from tests.integration.retrieval.evidence._corpus import (
    HARBOR_TEXT,
    BagOfWordsEmbedder,
    NoEntityExtractor,
    make_document,
)


_QUERY = "lighthouse crew repairs"
_TIMEOUT_SETTINGS = RetrievalSettings(rerank_timeout_seconds=0.05)


class _SlowReranker:
    """Reranker that takes longer than the configured rerank timeout."""

    async def __call__(self, query: str, texts: Sequence[str]) -> list[float]:
        """Sleep, then return scores that are never used."""
        await asyncio.sleep(2)
        return [1.0 for _ in texts]


async def _tools_with_state(
    store: GraphStore, harbor_key: str, reranker: Reranker | None
) -> tuple[dict[str, BaseTool], RunState]:
    """Build the core tools over one harbor document and return them by name."""
    history = ConversationHistory(store, project_id="rerank-state", agent_id="test")
    decisions = DecisionTraces(store, project_id="rerank-state", agent_id="test")
    tools, run_state = make_core_tools(
        graph_store=store,
        embedder=BagOfWordsEmbedder(),
        scope=frozenset({harbor_key}),
        task_name=f"rerank-{uuid4().hex}",
        history=history,
        decisions=decisions,
        fetched_ids=[],
        fetched_outcomes=[],
        max_tool_calls=30,
        retrieval_settings=_TIMEOUT_SETTINGS,
        reranker=reranker,
        timeout=30.0,
    )
    return {tool.name: tool for tool in tools}, run_state


@pytest.mark.parametrize("failed_stage", ["rerank", "run_status"])
async def test_a_failure_that_keeps_every_hit_does_not_flag_partial_retrieval(
    failed_stage: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The run state stays clean when the search is ok."""
    store = build_test_store()
    graph = await Graph.open(
        schema=GraphSchema(name="rerank-state", version="1", entities=[], relations=[]),
        graph_store=store,
        embedder=BagOfWordsEmbedder(),
        extractor=NoEntityExtractor(),
        extraction_settings=ExtractionSettings(mode="gliner"),
        chunker=Chunker(size=60),
    )
    run = uuid4().hex
    harbor_key = f"evidence://{run}/harbor"
    await await_indexes(store)
    await graph.add(documents=[make_document(harbor_key, HARBOR_TEXT)])
    try:
        reranker = _SlowReranker() if failed_stage == "rerank" else None
        tools, run_state = await _tools_with_state(store, harbor_key, reranker)
        if failed_stage == "run_status":
            original_execute_read = store.execute_read

            async def execute_read(
                query: str,
                parameters: Mapping[str, Any] | None = None,
                *,
                timeout: float | None = None,
            ) -> list[dict[str, Any]]:
                if query == runs_progress_query():
                    raise TimeoutError("run status read timed out")
                return await original_execute_read(query, parameters, timeout=timeout)

            monkeypatch.setattr(store, "execute_read", execute_read)

        found = json.loads(await tools["search_evidence"].ainvoke({"query": _QUERY}))

        assert [failure["leg"] for failure in found["failures"]] == [failed_stage]
        assert found["hits"]
        assert run_state.retrieval_failed is False
    finally:
        await store.close()
