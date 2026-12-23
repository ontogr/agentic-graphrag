"""Compare Python, built-in agent and MCP evidence tool behavior.

The draft citation tool has its own arguments. Evidence reads and citation
verdicts use the same scope and return the same underlying evidence.
"""

import inspect
from typing import Any

import pytest
from mcp import Client

from agrag.agents.tools.core import make_core_tools
from agrag.common.data_models.evidence import (
    CheckedAnswer,
    CitationResult,
    EvidenceSearchMode,
    EvidenceSearchResult,
    FetchResult,
)
from agrag.decisions import DecisionTraces
from agrag.evidence import (
    SearchCursorError,
    check_citations,
    contract,
    entity_search,
    explore_relationships,
    fetch_evidence,
    navigate_document_tree,
    search_evidence,
    search_themes,
)
from agrag.history import ConversationHistory
from agrag.mcp_server.server import build_server
from agrag.mcp_server.settings import McpServerSettings
from agrag.retrieval import RetrievalSettings
from tests.integration.retrieval.evidence._corpus import (
    GOLD_SENTENCE,
    BagOfWordsEmbedder,
)
from tests.integration.retrieval.evidence.conftest import EvidenceEnv


_QUERY = "do you keep and upload my activity to your database"

# tool name -> (model-facing arguments with defaults, injected argument names)
_PYTHON_CONTRACT: dict[str, tuple[dict[str, Any], set[str]]] = {
    "search_evidence": (
        {
            "query": inspect.Parameter.empty,
            "mode": EvidenceSearchMode.HYBRID,
            "limit": 10,
            "cursor": None,
        },
        {
            "store",
            "embedder",
            "scope",
            "vector_store",
            "reranker",
            "settings",
            "timeout",
        },
    ),
    "entity_search": (
        {
            "query": inspect.Parameter.empty,
            "labels": None,
            "mode": EvidenceSearchMode.HYBRID,
            "limit": 10,
            "support_limit": 3,
            "include_derived": True,
        },
        {"store", "embedder", "scope", "vector_store", "settings", "timeout"},
    ),
    "explore_relationships": (
        {
            "entity_id": inspect.Parameter.empty,
            "depth": 1,
            "relation_types": None,
            "max_nodes": 25,
            "max_edges": 50,
            "include_derived": True,
        },
        {"store", "scope", "timeout"},
    ),
    "navigate_document_tree": (
        {
            "evidence_id": inspect.Parameter.empty,
            "relation": inspect.Parameter.empty,
            "limit": 10,
            "max_chars": 12000,
        },
        {"store", "scope", "timeout"},
    ),
    "search_themes": (
        {"query": inspect.Parameter.empty, "limit": 5, "support_limit": 3},
        {"store", "embedder", "scope", "vector_store", "settings", "timeout"},
    ),
    "fetch_evidence": (
        {"evidence_ids": inspect.Parameter.empty},
        {"store", "scope", "timeout"},
    ),
    "check_citations": (
        {"evidence_ids": inspect.Parameter.empty},
        {"store", "fetched_ids", "scope", "timeout"},
    ),
}

_PYTHON_FUNCTIONS = {
    "search_evidence": search_evidence,
    "entity_search": entity_search,
    "explore_relationships": explore_relationships,
    "navigate_document_tree": navigate_document_tree,
    "search_themes": search_themes,
    "fetch_evidence": fetch_evidence,
    "check_citations": check_citations,
}

_SURFACE_ONLY_ARGUMENTS = {"ctx", "callbacks"}


def _strip_titles(node: Any) -> Any:
    """Return a schema copy without the cosmetic title keys."""
    if isinstance(node, dict):
        return {
            key: _strip_titles(value) for key, value in node.items() if key != "title"
        }
    if isinstance(node, list):
        return [_strip_titles(item) for item in node]
    return node


def _mcp_settings(env: EvidenceEnv) -> McpServerSettings:
    """Return server settings whose scope holds two of the authored documents."""
    return McpServerSettings(
        scope_document_keys=f"{env.keep},{env.harbor}",
        _env_file=None,
    )


def _agent_tools(env: EvidenceEnv) -> dict[str, Any]:
    """Build the agent tools over the corpus scope and index them by name."""
    history = ConversationHistory(
        env.store, project_id="parity", agent_id="parity-test"
    )
    decisions = DecisionTraces(env.store, project_id="parity", agent_id="parity-test")
    tools, _ = make_core_tools(
        graph_store=env.store,
        embedder=BagOfWordsEmbedder(),
        scope=frozenset({env.keep, env.harbor}),
        task_name="parity-task",
        history=history,
        decisions=decisions,
        fetched_ids=[],
        fetched_outcomes=[],
        max_tool_calls=30,
        retrieval_settings=RetrievalSettings(),
    )
    return {tool.name: tool for tool in tools}


def _agent_schema(tool: Any) -> dict[str, Any]:
    """Return the normalized JSON schema of an agent tool's arguments."""
    return _strip_titles(tool.args_schema.model_json_schema())


class TestParity:
    """Shared evidence operations agree across the public entry points."""

    async def test_python_functions_take_the_model_facing_arguments(
        self, evidence_env: EvidenceEnv
    ) -> None:
        """Each Python function's signature matches the documented contract."""
        for name, (arguments, injected) in _PYTHON_CONTRACT.items():
            function = _PYTHON_FUNCTIONS[name]
            parameters = inspect.signature(function).parameters
            actual_injected = {
                parameter
                for parameter, spec in parameters.items()
                if parameter not in arguments
            }
            assert actual_injected == injected, name
            for argument, default in arguments.items():
                assert parameters[argument].default == default, (name, argument)
                if default is not inspect.Parameter.empty:
                    assert (
                        parameters[argument].kind is inspect.Parameter.KEYWORD_ONLY
                    ), (name, argument)

    async def test_agent_and_mcp_argument_schemas_share_evidence_inputs(
        self, evidence_env: EvidenceEnv
    ) -> None:
        """The MCP citation tool accepts a draft and the other tools share inputs."""
        agent_tools = _agent_tools(evidence_env)
        server = build_server(
            evidence_env.store,
            BagOfWordsEmbedder(),
            _mcp_settings(evidence_env),
        )
        async with Client(server) as client:
            listing = await client.list_tools()
        mcp_schemas = {
            tool.name: _strip_titles(tool.input_schema) for tool in listing.tools
        }

        assert set(mcp_schemas["agrag_check_citations"]["properties"]) == {
            "question",
            "draft",
        }
        for name in _PYTHON_CONTRACT.keys() - {"check_citations"}:
            agent_properties = {
                argument: spec
                for argument, spec in _agent_schema(agent_tools[name])[
                    "properties"
                ].items()
                if argument not in _SURFACE_ONLY_ARGUMENTS
            }
            mcp_properties = mcp_schemas[f"agrag_{name}"]["properties"]
            assert set(agent_properties) == set(mcp_properties), name
            for argument in mcp_properties:
                expected = agent_properties[argument]
                if (name, argument) == ("search_evidence", "limit"):
                    # MCP search defaults to 5 passages; the agent keeps 10.
                    expected = {**expected, "default": 5}
                assert expected == mcp_properties[argument], (name, argument)

    async def test_agent_descriptions_come_from_the_contract(
        self, evidence_env: EvidenceEnv
    ) -> None:
        """The built-in agent describes each tool with the evidence contract."""
        descriptions = {
            "search_evidence": contract.SEARCH_EVIDENCE,
            "entity_search": contract.ENTITY_SEARCH,
            "explore_relationships": contract.EXPLORE_RELATIONSHIPS,
            "navigate_document_tree": contract.NAVIGATE_DOCUMENT_TREE,
            "search_themes": contract.SEARCH_THEMES,
            "fetch_evidence": contract.FETCH_EVIDENCE,
            "check_citations": contract.CHECK_CITATIONS,
        }
        agent_tools = _agent_tools(evidence_env)
        for name, description in descriptions.items():
            assert agent_tools[name].description == description, name

    async def test_search_returns_the_same_hits_on_all_three_surfaces(
        self, evidence_env: EvidenceEnv
    ) -> None:
        """Python, the agent tool and the MCP tool rank the same hits first."""
        scope = frozenset({evidence_env.keep, evidence_env.harbor})
        python_result = await search_evidence(
            evidence_env.store,
            BagOfWordsEmbedder(),
            _QUERY,
            limit=3,
            scope=scope,
        )
        agent_tools = _agent_tools(evidence_env)
        agent_result = EvidenceSearchResult.model_validate_json(
            await agent_tools["search_evidence"].ainvoke({"query": _QUERY, "limit": 3})
        )
        server = build_server(
            evidence_env.store,
            BagOfWordsEmbedder(),
            _mcp_settings(evidence_env),
        )
        async with Client(server) as client:
            call = await client.call_tool(
                "agrag_search_evidence", {"query": _QUERY, "limit": 3}
            )
            assert not call.is_error
            mcp_result = EvidenceSearchResult.model_validate(call.structured_content)

        assert python_result.status == agent_result.status == mcp_result.status
        python_ids = [hit.evidence_id for hit in python_result.hits]
        assert python_ids == [hit.evidence_id for hit in agent_result.hits]
        assert python_ids == [hit.evidence_id for hit in mcp_result.hits]

    async def test_surfaces_continue_each_others_cursors_and_explain_a_stale_one(
        self, evidence_env: EvidenceEnv
    ) -> None:
        """A cursor passes between surfaces, and a stale one comes back as text."""
        scope = frozenset({evidence_env.keep, evidence_env.harbor})

        async def python_search(
            limit: int, cursor: str | None = None
        ) -> EvidenceSearchResult:
            return await search_evidence(
                evidence_env.store,
                BagOfWordsEmbedder(),
                _QUERY,
                limit=limit,
                cursor=cursor,
                scope=scope,
            )

        def arguments(cursor: str | None) -> dict[str, Any]:
            return {"query": _QUERY, "limit": 1, "cursor": cursor}

        whole = await python_search(4)
        first = await python_search(1)
        agent_search = _agent_tools(evidence_env)["search_evidence"]
        server = build_server(
            evidence_env.store, BagOfWordsEmbedder(), _mcp_settings(evidence_env)
        )
        async with Client(server) as client:
            agent = EvidenceSearchResult.model_validate_json(
                await agent_search.ainvoke(arguments(first.next_cursor))
            )
            call = await client.call_tool(
                "agrag_search_evidence", arguments(agent.next_cursor)
            )
            assert not call.is_error, call.content
            served = EvidenceSearchResult.model_validate(call.structured_content)
            last = await python_search(1, served.next_cursor)

            await evidence_env.graph.update(evidence_env.keep, text=GOLD_SENTENCE)
            with pytest.raises(SearchCursorError) as error:
                await python_search(1, first.next_cursor)
            with pytest.raises(SearchCursorError) as agent_error:
                await agent_search.ainvoke(arguments(first.next_cursor))
            served_stale = await client.call_tool(
                "agrag_search_evidence", arguments(first.next_cursor)
            )

        pages = [first, agent, served, last]
        assert [hit.evidence_id for page in pages for hit in page.hits] == [
            hit.evidence_id for hit in whole.hits
        ]
        assert str(agent_error.value) == str(error.value)
        assert served_stale.is_error
        assert str(error.value) in str(served_stale.content)

    async def test_fetch_and_citations_track_the_same_outcomes(
        self, evidence_env: EvidenceEnv
    ) -> None:
        """Fetch returns a FetchResult and citation checks agree on all surfaces."""
        scope = frozenset({evidence_env.keep, evidence_env.harbor})
        search = await search_evidence(
            evidence_env.store,
            BagOfWordsEmbedder(),
            _QUERY,
            limit=2,
            scope=scope,
        )
        ids = [hit.evidence_id for hit in search.hits]
        assert ids

        python_fetch = await fetch_evidence(evidence_env.store, ids, scope=scope)
        fetched_ok = [
            outcome.evidence_id
            for outcome in python_fetch.outcomes
            if outcome.status.value == "ok"
        ]
        python_checks = await check_citations(
            evidence_env.store, ids, fetched_ok, scope=scope
        )

        agent_tools = _agent_tools(evidence_env)
        agent_fetch = FetchResult.model_validate_json(
            await agent_tools["fetch_evidence"].ainvoke({"evidence_ids": ids})
        )
        agent_checks = CitationResult.model_validate_json(
            await agent_tools["check_citations"].ainvoke({"evidence_ids": ids})
        )
        server = build_server(
            evidence_env.store,
            BagOfWordsEmbedder(),
            _mcp_settings(evidence_env),
        )
        async with Client(server) as client:
            fetch_call = await client.call_tool(
                "agrag_fetch_evidence", {"evidence_ids": ids}
            )
            assert not fetch_call.is_error
            mcp_fetch = FetchResult.model_validate(fetch_call.structured_content)
            citation_call = await client.call_tool(
                "agrag_check_citations",
                {
                    "question": "What does the source say?",
                    "draft": f"Claim [{', '.join(ids)}].",
                },
            )
            assert not citation_call.is_error
            mcp_checks = CheckedAnswer.model_validate(citation_call.structured_content)

        assert [
            outcome.model_dump(mode="json") for outcome in python_fetch.outcomes
        ] == [outcome.model_dump(mode="json") for outcome in agent_fetch.outcomes]
        assert [
            outcome.model_dump(mode="json") for outcome in python_fetch.outcomes
        ] == [outcome.model_dump(mode="json") for outcome in mcp_fetch.outcomes]
        for checks in (agent_checks, mcp_checks):
            assert [check.model_dump(mode="json") for check in checks.checks] == [
                check.model_dump(mode="json") for check in python_checks.checks
            ]

    async def test_unknown_label_gets_the_same_error_on_both_surfaces(
        self, evidence_env: EvidenceEnv
    ) -> None:
        """The agent and MCP carry the same schema argument error to the client."""
        agent_tools = _agent_tools(evidence_env)
        agent_output = await agent_tools["entity_search"].ainvoke(
            {"query": _QUERY, "labels": ["Company"]}
        )
        server = build_server(
            evidence_env.store,
            BagOfWordsEmbedder(),
            _mcp_settings(evidence_env),
        )
        async with Client(server) as client:
            call = await client.call_tool(
                "agrag_entity_search", {"query": _QUERY, "labels": ["Company"]}
            )

        assert call.is_error
        expected = "Unknown entity label 'Company'."
        assert expected in agent_output
        assert expected in str(call.content)
