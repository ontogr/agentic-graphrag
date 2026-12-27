"""Compare Python, built-in agent and MCP evidence tool behavior.

Evidence reads and citation verdicts use the same scope and return the same
underlying evidence on the library and built-in agent surfaces.
"""

import inspect
from typing import Any

from mcp import Client

from agrag.agents.tools.core import make_core_tools
from agrag.common.data_models.evidence import CitationResult, FetchResult
from agrag.decisions import DecisionTraces
from agrag.evidence import (
    check_citations,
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
from tests.integration.retrieval.evidence._corpus import BagOfWordsEmbedder
from tests.integration.retrieval.evidence.conftest import EvidenceEnv


_QUERY = "do you keep and upload my activity to your database"

_PYTHON_FUNCTIONS = {
    "search_evidence": search_evidence,
    "entity_search": entity_search,
    "explore_relationships": explore_relationships,
    "navigate_document_tree": navigate_document_tree,
    "search_themes": search_themes,
    "fetch_evidence": fetch_evidence,
    "check_citations": check_citations,
}

_MCP_FUNCTIONS = {"search_themes"}

_SURFACE_ONLY_ARGUMENTS = {"ctx", "callbacks", "attribute_to_task"}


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

    async def test_agent_and_mcp_argument_schemas_share_evidence_inputs(
        self, evidence_env: EvidenceEnv
    ) -> None:
        """The MCP search tools and the agent tools take the same evidence inputs."""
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

        for name in _PYTHON_FUNCTIONS.keys() - {"check_citations"}:
            agent_properties = {
                argument: spec
                for argument, spec in _agent_schema(agent_tools[name])[
                    "properties"
                ].items()
                if argument not in _SURFACE_ONLY_ARGUMENTS
            }
            parameters = inspect.signature(_PYTHON_FUNCTIONS[name]).parameters
            for argument, spec in agent_properties.items():
                assert parameters[argument].default == spec.get(
                    "default", inspect.Parameter.empty
                ), (name, argument)
            if name not in _MCP_FUNCTIONS:
                continue
            mcp_properties = mcp_schemas[f"agrag_{name}"]["properties"]
            assert set(agent_properties) == set(mcp_properties), name
            for argument in mcp_properties:
                expected = agent_properties[argument]
                assert expected == mcp_properties[argument], (name, argument)

    async def test_fetch_and_citations_track_the_same_outcomes(
        self, evidence_env: EvidenceEnv
    ) -> None:
        """Fetch returns a FetchResult and citation checks agree for the agent."""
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

        assert [
            outcome.model_dump(mode="json") for outcome in python_fetch.outcomes
        ] == [outcome.model_dump(mode="json") for outcome in agent_fetch.outcomes]
        assert [check.model_dump(mode="json") for check in agent_checks.checks] == [
            check.model_dump(mode="json") for check in python_checks.checks
        ]
