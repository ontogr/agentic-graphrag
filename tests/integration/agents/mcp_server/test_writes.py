"""Exercise task and decision tools through the in-memory MCP client.

The test uses the isolated integration Neo4j service and a unique project id.
It checks tool discovery, authorization, event persistence and retry behavior
through the same public client calls used by an MCP host.
"""

import asyncio
import hashlib
import json
import re
from collections.abc import AsyncIterator
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
from mcp import Client
from mcp.types import ElicitResult, TextContent

import agrag.mcp_server.confirm as confirm_module
from agrag.common.data_models.chunk import CHUNK_FULLTEXT_PROPERTIES, CHUNK_LABEL
from agrag.common.data_models.decision import DocumentSupportInput
from agrag.common.data_models.task import EventKind
from agrag.cypher.schema import FULLTEXT_COPY_PREFIX, fulltext_index_name
from agrag.decisions import DecisionTraces
from agrag.evidence import fetch_evidence
from agrag.graphdb.base import GraphStore
from agrag.graphdb.falkordb import FalkorDBGraphStore
from agrag.history.tasks import ConversationHistory
from agrag.ingestion.graph import Graph
from agrag.mcp_server.server import build_server
from agrag.mcp_server.settings import McpServerSettings
from tests.integration._backend import await_indexes
from tests.integration.agents.mcp_server._graph_client import text_of
from tests.integration.retrieval.evidence import _scripted as scripted
from tests.integration.retrieval.evidence._corpus import (
    HARBOR_SENTENCE,
    HARBOR_TEXT,
    HARBOR_TEXT_V2,
    KEEP_TEXT,
    BagOfWordsEmbedder,
    make_document,
    span_evidence_id,
)
from tests.integration.retrieval.evidence.conftest import EvidenceEnv


@pytest.fixture
async def history_identity(
    evidence_env: EvidenceEnv,
) -> AsyncIterator[tuple[str, str]]:
    """Create a project identity and remove its history nodes afterwards."""
    project_id = f"mcp-{uuid4().hex}"
    agent_id = f"agent-{uuid4().hex}"
    try:
        yield project_id, agent_id
    finally:
        await evidence_env.store.execute_write(
            "MATCH (d:Decision {project_id: $project_id}) "
            "OPTIONAL MATCH (d)-[:HAS_SUPPORT]->(s) DETACH DELETE s, d",
            {"project_id": project_id},
        )
        await evidence_env.store.execute_write(
            "MATCH (t:HistoryTask {project_id: $project_id}) "
            "OPTIONAL MATCH (t)-[:HAS_EVENT|HAS_STEP]->(child) "
            "DETACH DELETE child, t",
            {"project_id": project_id},
        )
        await evidence_env.store.execute_write(
            "MATCH (r:HistoryRequest {project_id: $project_id}) DETACH DELETE r",
            {"project_id": project_id},
        )
        await evidence_env.store.execute_write(
            "MATCH (p:HistoryProject {project_id: $project_id}) DETACH DELETE p",
            {"project_id": project_id},
        )


class TestMcpHistoryTools:
    """MCP task and decision writes preserve scope and retry guarantees."""

    async def test_partial_read_flags_decision_when_document_changes(
        self, evidence_env: EvidenceEnv, history_identity: tuple[str, str]
    ) -> None:
        """Text from an incomplete fetch can put a decision back in review."""
        project_id, agent_id = history_identity
        await evidence_env.graph.update(evidence_env.harbor, text=HARBOR_TEXT_V2)
        content_end = len(HARBOR_TEXT_V2.rstrip())
        start = content_end - 40
        partial_id = span_evidence_id(
            evidence_env.harbor, HARBOR_TEXT_V2, start, len(HARBOR_TEXT_V2)
        )
        settings = McpServerSettings(
            scope_document_keys=evidence_env.harbor,
            project_id=project_id,
            agent_id=agent_id,
            read_only=False,
        )
        server = build_server(evidence_env.store, BagOfWordsEmbedder(), settings)
        async with Client(server) as client:
            await client.call_tool(
                "agrag_create_task",
                {
                    "task_name": "harbor",
                    "goal": "Review the log",
                    "request_id": "create-harbor",
                },
            )
            event = await client.call_tool(
                "agrag_record_event",
                {
                    "task_name": "harbor",
                    "kind": "note",
                    "payload": "Review the log",
                    "request_id": "harbor-note",
                },
            )
            fetch_reply = await client.call_tool("agrag_open", {"ids": [partial_id]})
            opened_text = text_of(fetch_reply)
            assert "Only this part of the named place is stored" in opened_text
            assert HARBOR_TEXT_V2[start:content_end] in opened_text
            arguments = {
                "task_name": "harbor",
                "choice_key": "keep-log",
                "conclusion": "Keep the log.",
                "rationale": "The log records harbor activity.",
                "request_id": "keep-log",
                "assumptions": [],
                "open_questions": [],
                "supports": [
                    {
                        "task_name": "harbor",
                        "sequence": event.structured_content["event"]["sequence"],
                    }
                ],
            }
            recorded = await client.call_tool("agrag_record_decision", arguments)
            await client.call_tool("agrag_open", {"ids": [partial_id]})
            retried = await client.call_tool("agrag_record_decision", arguments)
            assert retried.structured_content == recorded.structured_content
            decision = recorded.structured_content["decision"]
            assert decision["review_state"] == "clear"

            await evidence_env.graph.add(
                documents=[
                    make_document(evidence_env.harbor, "Revised lighthouse log.")
                ]
            )

            reviewed = await client.call_tool(
                "agrag_get_decision", {"decision_id": decision["id"]}
            )
            assert (
                reviewed.structured_content["decision"]["review_reason"]
                == "consulted_source_changed"
            )

    async def test_decision_page_drops_passage_texts_before_the_limit_fails(
        self, evidence_env: EvidenceEnv, history_identity: tuple[str, str]
    ) -> None:
        """A full page of passage-changed decisions is sent without its texts."""
        project_id, agent_id = history_identity
        scope = frozenset({evidence_env.harbor})
        evidence_id = span_evidence_id(
            evidence_env.harbor, HARBOR_TEXT, 0, len(HARBOR_TEXT)
        )
        fetched = await fetch_evidence(evidence_env.store, [evidence_id], scope=scope)
        tasks = ConversationHistory(
            evidence_env.store, project_id=project_id, agent_id=agent_id
        )
        decisions = DecisionTraces(
            evidence_env.store,
            project_id=project_id,
            agent_id=agent_id,
            scope=scope,
        )
        for index in range(20):
            name = f"page-{index}"
            await tasks.create_task(name, "decide from the harbor log")
            await tasks.record_event(name, EventKind.NOTE, payload="page fixture")
            recorded = await decisions.record_decision(
                name,
                f"page-choice-{index}",
                "keep the gasket record",
                "page fixture",
                supports=[DocumentSupportInput(evidence_id=evidence_id)],
                fetched_evidence=fetched.outcomes,
            )
            assert recorded.recorded
        await evidence_env.graph.add(
            documents=[make_document(evidence_env.harbor, HARBOR_TEXT_V2)]
        )
        settings = McpServerSettings(
            scope_document_keys=evidence_env.harbor,
            project_id=project_id,
            agent_id=agent_id,
            read_only=True,
        )
        async with Client(
            build_server(evidence_env.store, BagOfWordsEmbedder(), settings)
        ) as client:
            reply = await client.call_tool(
                "agrag_list_decisions_for_review", {"limit": 20}
            )
        assert not reply.is_error
        full = reply.structured_content
        full_staleness = full["decisions"][0]["supports"][0]["staleness"]
        assert full_staleness["status"] == "passage_changed"
        assert full_staleness["old_text"]
        assert len(full["decisions"]) == 20

        limit = len(json.dumps(full, separators=(",", ":"))) - 5000
        settings = McpServerSettings(
            scope_document_keys=evidence_env.harbor,
            project_id=project_id,
            agent_id=agent_id,
            read_only=True,
            max_response_chars=limit,
        )
        async with Client(
            build_server(evidence_env.store, BagOfWordsEmbedder(), settings)
        ) as client:
            reply = await client.call_tool(
                "agrag_list_decisions_for_review", {"limit": 20}
            )
        assert not reply.is_error
        slim = reply.structured_content
        assert len(slim["decisions"]) == 20
        slim_staleness = slim["decisions"][0]["supports"][0]["staleness"]
        assert slim_staleness["status"] == "passage_changed"
        assert slim_staleness["label"] == full_staleness["label"]
        assert slim_staleness["old_text"] is None
        assert slim_staleness["new_text"] is None

    async def test_tools_persist_scoped_events_and_gate_rejection(  # noqa: PLR0915
        self,
        evidence_env: EvidenceEnv,
        history_identity: tuple[str, str],
    ) -> None:
        """Write tools persist events, while settings control each write gate."""
        project_id, agent_id = history_identity
        base = McpServerSettings(
            scope_document_keys=evidence_env.keep,
            project_id=project_id,
            agent_id=agent_id,
            read_only=False,
        )
        server = build_server(evidence_env.store, BagOfWordsEmbedder(), base)

        async with Client(server) as client:
            tool_list = await client.list_tools()
            names = {tool.name for tool in tool_list.tools}
            create_schema = next(
                tool.input_schema
                for tool in tool_list.tools
                if tool.name == "agrag_create_task"
            )
            assert "project_id" not in create_schema["properties"]
            assert "agent_id" not in create_schema["properties"]
            decision_schema = next(
                tool.input_schema
                for tool in tool_list.tools
                if tool.name == "agrag_record_decision"
            )
            assert "fetched_evidence" not in decision_schema["properties"]
            tool_by_name = {tool.name: tool for tool in tool_list.tools}
            create_annotations = tool_by_name["agrag_create_task"].annotations
            if create_annotations is None:
                pytest.fail("create_task must expose its tool annotations")
            read_annotations = tool_by_name["agrag_get_task"].annotations
            if read_annotations is None:
                pytest.fail("get_task must expose its tool annotations")
            assert create_annotations.read_only_hint is False
            assert read_annotations.read_only_hint is True
            assert {
                "agrag_create_task",
                "agrag_record_event",
                "agrag_set_step",
                "agrag_get_task",
                "agrag_list_events",
                "agrag_fetch_event",
                "agrag_list_steps",
                "agrag_record_decision",
                "agrag_supersede_decision",
                "agrag_search_decisions",
                "agrag_list_conflicts",
                "agrag_get_decision",
                "agrag_list_decisions",
                "agrag_list_decisions_for_review",
                "agrag_reaffirm_decision",
                "agrag_continue_decision_review",
            } <= names
            assert "agrag_reject_decision" in names
            create = await client.call_tool(
                "agrag_create_task",
                {
                    "task_name": "mcp task",
                    "goal": "record an event",
                    "request_id": "create-once",
                },
            )
            assert create.structured_content["recorded"] is True
            assert create.structured_content["task"]["author"] == agent_id
            event_arguments = {
                "task_name": "mcp task",
                "kind": EventKind.MESSAGE.value,
                "payload": "event from the MCP host",
                "request_id": "event-once",
                "role": "user",
            }
            first = await client.call_tool("agrag_record_event", event_arguments)
            retry = await client.call_tool("agrag_record_event", event_arguments)
            event = first.structured_content["event"]
            assert event["sequence"] == 1
            assert event["payload"] == "event from the MCP host"
            assert retry.structured_content == first.structured_content
            reused_request = await client.call_tool(
                "agrag_record_event",
                {**event_arguments, "payload": "different event body"},
            )
            assert reused_request.structured_content["recorded"] is False
            assert reused_request.structured_content["error"] == "request_id_reused"
            long_payload = "x" * 32_001
            long_event = await client.call_tool(
                "agrag_record_event",
                {
                    "task_name": "mcp task",
                    "kind": "tool_result",
                    "payload": long_payload,
                    "request_id": "long-event-once",
                    "tool_name": "search",
                },
            )
            assert long_event.structured_content["event"]["truncated"] is True
            assert long_event.structured_content["event"]["payload_sha256"] == (
                hashlib.sha256(long_payload.encode()).hexdigest()
            )
            tool_call = await client.call_tool(
                "agrag_record_event",
                {
                    "task_name": "mcp task",
                    "kind": "tool_call",
                    "payload": "search for the recorded event",
                    "request_id": "tool-call-once",
                    "tool_name": "search",
                },
            )
            assert tool_call.structured_content["event"]["kind"] == "tool_call"
            listed = await client.call_tool(
                "agrag_list_events", {"task_name": "mcp task", "limit": 5}
            )
            assert [
                item["sequence"] for item in listed.structured_content["events"]
            ] == [1, 2, 3]
            fetched = await client.call_tool(
                "agrag_fetch_event", {"task_name": "mcp task", "sequence": 1}
            )
            assert fetched.structured_content["event"]["payload"] == (
                "event from the MCP host"
            )
            exact_event = await client.call_tool(
                "agrag_fetch_event", {"task_name": "mcp task", "sequence": 2}
            )
            assert exact_event.structured_content["event"]["sequence"] == 2
            assert exact_event.structured_content["event"]["kind"] == "tool_result"
            evidence_id = span_evidence_id(
                evidence_env.keep, KEEP_TEXT, 0, len(KEEP_TEXT)
            )
            missing_fetch = await client.call_tool(
                "agrag_record_decision",
                {
                    "task_name": "mcp task",
                    "choice_key": "unfetched-support",
                    "conclusion": "Reject this write.",
                    "rationale": "The evidence was not fetched.",
                    "supports": [{"evidence_id": evidence_id}],
                    "assumptions": [],
                    "open_questions": [],
                    "request_id": "unfetched-decision",
                },
            )
            assert missing_fetch.structured_content["recorded"] is False
            assert missing_fetch.structured_content["error"] == "support_not_fetched"
            evidence_fetch = await client.call_tool(
                "agrag_open", {"ids": [evidence_id]}
            )
            assert evidence_fetch.is_error is False
            assert "Original text" in text_of(evidence_fetch)
            step = await client.call_tool(
                "agrag_set_step",
                {
                    "task_name": "mcp task",
                    "name": "capture event",
                    "state": "completed",
                    "result_event_sequence": 1,
                    "result_basis": "supported",
                    "supports": [{"evidence_id": evidence_id}],
                    "request_id": "step-once",
                },
            )
            assert step.structured_content["recorded"] is True
            steps = await client.call_tool(
                "agrag_list_steps", {"task_name": "mcp task", "state": "completed"}
            )
            assert steps.structured_content["steps"][0]["result_basis"] == "supported"
            task_view = await client.call_tool(
                "agrag_get_task", {"task_name": "mcp task"}
            )
            assert task_view.structured_content["found"] is True
            decision = await client.call_tool(
                "agrag_record_decision",
                {
                    "task_name": "mcp task",
                    "choice_key": "store-event",
                    "conclusion": "Keep the event",
                    "rationale": "The recorded event supports this choice.",
                    "supports": [
                        {"task_name": "mcp task", "sequence": 1},
                        {"evidence_id": evidence_id},
                    ],
                    "assumptions": [],
                    "open_questions": [],
                    "request_id": "decision-once",
                },
            )
            decision_id = decision.structured_content["decision"]["id"]
            replacement = await client.call_tool(
                "agrag_supersede_decision",
                {
                    "decision_id": decision_id,
                    "conclusion": "Keep the event after review",
                    "rationale": "The event remains relevant.",
                    "reason": "Clarified the decision.",
                    "supports": [{"task_name": "mcp task", "sequence": 1}],
                    "assumptions": [],
                    "open_questions": [],
                    "request_id": "decision-replacement",
                },
            )
            assert replacement.structured_content["recorded"] is True
            original = await client.call_tool(
                "agrag_get_decision", {"decision_id": decision_id}
            )
            assert original.structured_content["decision"]["state"] == "superseded"
            decision_id = replacement.structured_content["decision"]["id"]
            history = await client.call_tool(
                "agrag_list_decisions", {"task_name": "mcp task"}
            )
            assert history.structured_content["page"]["decision_count"] == 2
            review_list = await client.call_tool("agrag_list_decisions_for_review", {})
            assert (
                review_list.structured_content["decisions"][0]["review_state"]
                == "unknown"
            )
            propagation = await client.call_tool(
                "agrag_continue_decision_review", {"limit": 5}
            )
            assert propagation.structured_content["result"] == 1
            reviewed = await client.call_tool("agrag_list_decisions_for_review", {})
            assert reviewed.structured_content["decisions"] == []

            reaffirm_task = await client.call_tool(
                "agrag_create_task",
                {
                    "task_name": "reaffirm task",
                    "goal": "reaffirm a supported decision",
                    "request_id": "reaffirm-task-once",
                },
            )
            assert reaffirm_task.structured_content["recorded"] is True
            reaffirm_decision = await client.call_tool(
                "agrag_record_decision",
                {
                    "task_name": "reaffirm task",
                    "choice_key": "reaffirm-choice",
                    "conclusion": "Keep the documented activity.",
                    "rationale": "The source passage supports the conclusion.",
                    "supports": [{"evidence_id": evidence_id}],
                    "assumptions": [],
                    "open_questions": [],
                    "request_id": "reaffirm-decision-once",
                },
            )
            reaffirm_id = reaffirm_decision.structured_content["decision"]["id"]
            reaffirmed = await client.call_tool(
                "agrag_reaffirm_decision",
                {
                    "decision_id": reaffirm_id,
                    "evidence_ids": [evidence_id],
                    "reason": "The current source still supports it.",
                    "request_id": "reaffirm-once",
                },
            )
            assert reaffirmed.structured_content["recorded"] is True
            assert reaffirmed.structured_content["decision"]["review_state"] == "clear"
            other_task_created = await client.call_tool(
                "agrag_create_task",
                {
                    "task_name": "another task",
                    "goal": "compare the decision",
                    "request_id": "other-task-once",
                },
            )
            assert other_task_created.structured_content["recorded"] is True
            conflict_decision = await client.call_tool(
                "agrag_record_decision",
                {
                    "task_name": "another task",
                    "choice_key": "store-event",
                    "conclusion": "Do not keep the event",
                    "rationale": "The contrary decision is a precedent.",
                    "supports": [{"task_name": "mcp task", "sequence": 1}],
                    "assumptions": [],
                    "open_questions": [],
                    "request_id": "conflict-decision-once",
                },
            )
            assert conflict_decision.structured_content["recorded"] is True
            conflicts = await client.call_tool("agrag_list_conflicts", {})
            assert conflicts.structured_content["groups"][0]["choice_key"] == (
                "store-event"
            )
            precedents = await client.call_tool(
                "agrag_search_decisions", {"query": "Keep", "limit": 5}
            )
            assert precedents.structured_content["hits"]
            preview_reject = await client.call_tool(
                "agrag_reject_decision",
                {
                    "decision_id": decision_id,
                    "reason": "The decision is no longer accepted.",
                    "request_id": "reject-preview",
                },
            )
            assert preview_reject.structured_content["confirmation_token"]
            still_active = await client.call_tool(
                "agrag_get_decision", {"decision_id": decision_id}
            )
            assert still_active.structured_content["decision"]["state"] == "active"

        read_only = base.model_copy(update={"read_only": True})
        async with Client(
            build_server(evidence_env.store, BagOfWordsEmbedder(), read_only)
        ) as client:
            hidden = await client.list_tools()
            hidden_names = {tool.name for tool in hidden.tools}
            assert "agrag_record_event" in hidden_names
            assert "agrag_reaffirm_decision" in hidden_names
            assert "agrag_continue_decision_review" in hidden_names
            denied = await client.call_tool(
                "agrag_record_event",
                {
                    "task_name": "mcp task",
                    "kind": "note",
                    "payload": "must not be written",
                    "request_id": "denied-write",
                },
            )
            assert denied.is_error is True
            existing = await client.call_tool(
                "agrag_list_events", {"task_name": "mcp task", "limit": 5}
            )
            assert len(existing.structured_content["events"]) == 3

        other_scope = read_only.model_copy(
            update={"project_id": f"other-{uuid4().hex}"}
        )
        async with Client(
            build_server(evidence_env.store, BagOfWordsEmbedder(), other_scope)
        ) as client:
            hidden_task = await client.call_tool(
                "agrag_get_task", {"task_name": "mcp task"}
            )
            assert hidden_task.structured_content["found"] is False
            hidden_events = await client.call_tool(
                "agrag_list_events", {"task_name": "mcp task", "limit": 5}
            )
            assert hidden_events.structured_content["found"] is False
            hidden_decision = await client.call_tool(
                "agrag_get_decision", {"decision_id": decision_id}
            )
            assert hidden_decision.structured_content["found"] is False

        async with Client(
            build_server(evidence_env.store, BagOfWordsEmbedder(), base)
        ) as client:
            reject_tools = await client.list_tools()
            annotations = next(
                tool
                for tool in reject_tools.tools
                if tool.name == "agrag_reject_decision"
            ).annotations
            if annotations is None:
                pytest.fail("reject_decision must expose its tool annotations")
            assert annotations.destructive_hint is True
            arguments = {
                "decision_id": decision_id,
                "reason": "The decision is no longer accepted.",
                "request_id": "reject-once",
            }
            preview = await client.call_tool("agrag_reject_decision", arguments)
            token = preview.structured_content["confirmation_token"]
            rejected = await client.call_tool(
                "agrag_reject_decision", {**arguments, "confirmation_token": token}
            )
            assert rejected.structured_content["recorded"] is True
            persisted = await client.call_tool(
                "agrag_get_decision", {"decision_id": decision_id}
            )
            assert persisted.structured_content["decision"]["state"] == "rejected"

    async def test_mcp_refuses_the_supports_the_agent_refuses(
        self, evidence_env: EvidenceEnv, history_identity: tuple[str, str]
    ) -> None:
        """MCP decision writes refuse superseded and review-needing supports."""
        project_id, agent_id = history_identity
        settings = McpServerSettings(
            scope_document_keys=evidence_env.harbor,
            project_id=project_id,
            agent_id=agent_id,
            read_only=False,
        )
        server = build_server(evidence_env.store, BagOfWordsEmbedder(), settings)
        async with Client(server) as client:
            await client.call_tool(
                "agrag_create_task",
                {
                    "task_name": "harbor",
                    "goal": "Review the log",
                    "request_id": "create-harbor",
                },
            )
            evidence_id = span_evidence_id(
                evidence_env.harbor, HARBOR_TEXT, 0, len(HARBOR_TEXT)
            )
            await client.call_tool(
                "agrag_open",
                {"ids": [evidence_id]},
            )
            await evidence_env.graph.add(
                documents=[make_document(evidence_env.harbor, HARBOR_TEXT_V2)]
            )
            start = HARBOR_TEXT.index(HARBOR_SENTENCE)
            old_id = span_evidence_id(
                evidence_env.harbor, HARBOR_TEXT, start, start + len(HARBOR_SENTENCE)
            )
            stale = await client.call_tool("agrag_open", {"ids": [old_id]})
            assert "It is of an earlier version of the document." in (text_of(stale))
            refused = await client.call_tool(
                "agrag_record_decision",
                {
                    "task_name": "harbor",
                    "choice_key": "stale",
                    "conclusion": "Keep the log.",
                    "rationale": "Old text.",
                    "request_id": "stale-support",
                    "supports": [{"evidence_id": old_id}],
                    "assumptions": [],
                    "open_questions": [],
                },
            )
            assert refused.structured_content["recorded"] is False
            assert refused.structured_content["error"] == "support_not_current"

            current_id = span_evidence_id(
                evidence_env.harbor, HARBOR_TEXT_V2, 0, len(HARBOR_TEXT_V2)
            )
            await client.call_tool(
                "agrag_open",
                {"ids": [current_id]},
            )
            parent = await client.call_tool(
                "agrag_record_decision",
                {
                    "task_name": "harbor",
                    "choice_key": "parent",
                    "conclusion": "Keep the log.",
                    "rationale": "Current text.",
                    "request_id": "parent-decision",
                    "supports": [{"evidence_id": current_id}],
                    "assumptions": [],
                    "open_questions": [],
                },
            )
            assert parent.structured_content["recorded"] is True
            await evidence_env.graph.add(
                documents=[
                    make_document(evidence_env.harbor, "A changed lighthouse log.")
                ]
            )
            child = await client.call_tool(
                "agrag_record_decision",
                {
                    "task_name": "harbor",
                    "choice_key": "child",
                    "conclusion": "Close the log.",
                    "rationale": "Depends on parent.",
                    "request_id": "child-decision",
                    "supports": [
                        {"decision_id": parent.structured_content["decision"]["id"]}
                    ],
                    "assumptions": [],
                    "open_questions": [],
                },
            )
            assert child.structured_content["recorded"] is False
            assert child.structured_content["error"] == "support_needs_review"

    async def test_mcp_completed_step_needs_a_result(
        self, evidence_env: EvidenceEnv, history_identity: tuple[str, str]
    ) -> None:
        """A completed step without a result event through MCP is refused."""
        project_id, agent_id = history_identity
        settings = McpServerSettings(
            scope_document_keys=evidence_env.harbor,
            project_id=project_id,
            agent_id=agent_id,
            read_only=False,
        )
        server = build_server(evidence_env.store, BagOfWordsEmbedder(), settings)
        async with Client(server) as client:
            await client.call_tool(
                "agrag_create_task",
                {
                    "task_name": "steps",
                    "goal": "Record finished work",
                    "request_id": "create-steps",
                },
            )
            result = await client.call_tool(
                "agrag_set_step",
                {
                    "task_name": "steps",
                    "name": "finish",
                    "state": "completed",
                    "request_id": "result-missing",
                },
            )
            listed = await client.call_tool(
                "agrag_list_steps",
                {"task_name": "steps", "state": "completed", "limit": 10},
            )

            assert result.structured_content["recorded"] is False
            assert result.structured_content["error"] == "result_required"
            assert listed.structured_content["steps"] == []

    async def test_text_from_each_open_scope_supports_a_decision(
        self, evidence_env: EvidenceEnv, history_identity: tuple[str, str]
    ) -> None:
        """The printed ids of every open scope are accepted as decision supports."""
        project_id, agent_id = history_identity
        settings = McpServerSettings(
            scope_document_keys=evidence_env.harbor,
            project_id=project_id,
            agent_id=agent_id,
            read_only=False,
        )
        server = build_server(evidence_env.store, BagOfWordsEmbedder(), settings)
        start = HARBOR_TEXT.index(HARBOR_SENTENCE)
        sentence_id = span_evidence_id(
            evidence_env.harbor, HARBOR_TEXT, start, start + len(HARBOR_SENTENCE)
        )
        async with Client(server) as client:
            await client.call_tool(
                "agrag_create_task",
                {
                    "task_name": "scopes",
                    "goal": "Support from every scope",
                    "request_id": "create-scopes",
                },
            )
            found = await client.call_tool(
                "agrag_search", {"query": "lighthouse", "target": "passages"}
            )
            passage_id = re.search(r"\bP\d+[a-z]{4}\b", text_of(found))
            assert passage_id is not None
            cases = [(sentence_id, "window"), (passage_id[0], "next")]
            for number, (source, scope) in enumerate(cases):
                opened = await client.call_tool(
                    "agrag_open", {"ids": [source], "scope": scope}
                )
                printed = re.findall(r"ev1:[^\s\]]+", text_of(opened))
                assert printed, text_of(opened)
                recorded = await client.call_tool(
                    "agrag_record_decision",
                    {
                        "task_name": "scopes",
                        "choice_key": f"scope-{number}",
                        "conclusion": "Keep the log.",
                        "rationale": f"Support from {scope}.",
                        "request_id": f"scope-{number}",
                        "supports": [{"evidence_id": printed[0]}],
                        "assumptions": [],
                        "open_questions": [],
                    },
                )
                assert recorded.structured_content["recorded"] is True, scope

    async def test_split_text_supports_a_decision_only_after_its_last_piece(
        self, evidence_env: EvidenceEnv, history_identity: tuple[str, str]
    ) -> None:
        """Original text in several replies counts once its last piece arrived."""
        project_id, agent_id = history_identity
        key = evidence_env.key("long")
        text = "\n\n".join(
            f"Piece {number}. " + "The lock held the water level steady. " * 4
            for number in range(40)
        )
        await evidence_env.graph.add(documents=[make_document(key, text)])
        settings = McpServerSettings(
            scope_document_keys=key,
            project_id=project_id,
            agent_id=agent_id,
            max_reply_bytes=4000,
            read_only=False,
        )
        server = build_server(evidence_env.store, BagOfWordsEmbedder(), settings)
        whole = span_evidence_id(key, text, 0, len(text))

        def arguments(choice: str) -> dict[str, Any]:
            return {
                "task_name": "long",
                "choice_key": choice,
                "conclusion": "Keep the lock log.",
                "rationale": "The log covers the whole lock.",
                "request_id": choice,
                "supports": [{"evidence_id": whole}],
                "assumptions": [],
                "open_questions": [],
            }

        async with Client(server) as client:
            await client.call_tool(
                "agrag_create_task",
                {
                    "task_name": "long",
                    "goal": "Read the lock log",
                    "request_id": "create-long",
                },
            )
            first = text_of(await client.call_tool("agrag_open", {"ids": [whole]}))
            noted = await client.call_tool(
                "agrag_record_event",
                {
                    "task_name": "long",
                    "kind": "note",
                    "payload": "Read the first piece",
                    "request_id": "long-note",
                },
            )
            piece = await client.call_tool(
                "agrag_record_decision",
                {
                    "task_name": "long",
                    "choice_key": "piece",
                    "conclusion": "Keep the lock steady.",
                    "rationale": "The first piece says so.",
                    "request_id": "piece",
                    "assumptions": [],
                    "open_questions": [],
                    "supports": [
                        {
                            "task_name": "long",
                            "sequence": noted.structured_content["event"]["sequence"],
                        }
                    ],
                },
            )
            assert piece.structured_content["decision"]["review_state"] == "clear"
            page = first
            early = await client.call_tool("agrag_record_decision", arguments("early"))
            assert early.structured_content["recorded"] is False
            assert early.structured_content["error"] == "support_not_fetched"
            while cursors := re.findall(r'\{"cursor": "([^"]+)"\}', page):
                page = text_of(
                    await client.call_tool("agrag_open", {"cursor": cursors[0]})
                )
            late = await client.call_tool("agrag_record_decision", arguments("late"))

            await evidence_env.graph.add(
                documents=[make_document(key, text + " Revised.")]
            )
            reviewed = await client.call_tool(
                "agrag_get_decision",
                {"decision_id": piece.structured_content["decision"]["id"]},
            )
            assert (
                reviewed.structured_content["decision"]["review_reason"]
                == "consulted_source_changed"
            )

        assert "Characters 1 to" in first
        assert late.structured_content["recorded"] is True


class TestMcpScopeAttribution:
    """A task written in a session is hidden from a narrower scope."""

    async def test_task_written_after_reads_is_hidden_under_narrower_scope(
        self, evidence_env: EvidenceEnv, history_identity: tuple[str, str]
    ) -> None:
        """Documents read before a view is replaced still hide the task from them."""
        project_id, agent_id = history_identity
        shared_settings = {
            "project_id": project_id,
            "agent_id": agent_id,
            "read_only": False,
        }
        wide = build_server(
            evidence_env.store,
            BagOfWordsEmbedder(),
            McpServerSettings(
                scope_document_keys=f"{evidence_env.keep},{evidence_env.harbor}",
                **shared_settings,
            ),
        )
        narrow = build_server(
            evidence_env.store,
            BagOfWordsEmbedder(),
            McpServerSettings(scope_document_keys=evidence_env.keep, **shared_settings),
        )
        async with Client(narrow) as client:
            await client.call_tool(
                "agrag_create_task",
                {
                    "task_name": "contested",
                    "goal": "Keep the lighthouse notes",
                    "request_id": "contested-create",
                },
            )

        async with Client(wide) as client:
            await client.call_tool(
                "agrag_create_task",
                {
                    "task_name": "attributed",
                    "goal": "Read the harbor log",
                    "request_id": "attributed-create",
                },
            )
            start = HARBOR_TEXT.index(HARBOR_SENTENCE)
            harbor_id = span_evidence_id(
                evidence_env.harbor,
                HARBOR_TEXT,
                start,
                start + len(HARBOR_SENTENCE),
            )
            opened = await client.call_tool("agrag_open", {"ids": [harbor_id]})
            assert HARBOR_SENTENCE in text_of(opened)
            await client.call_tool("agrag_search", {"query": "lighthouse"})
            await evidence_env.graph.add(
                documents=[make_document(evidence_env.keep, KEEP_TEXT + " Revised.")]
            )
            replaced = await client.call_tool("agrag_search", {"query": "lighthouse"})
            assert "This changed since your last call" in text_of(replaced)
            recorded = await client.call_tool(
                "agrag_record_event",
                {
                    "task_name": "attributed",
                    "kind": "note",
                    "payload": "Checked the log",
                    "request_id": "attributed-note",
                },
            )
            assert recorded.structured_content["recorded"] is True
            refused = await client.call_tool(
                "agrag_create_task",
                {
                    "task_name": "contested",
                    "goal": "Read the harbor log",
                    "request_id": "contested-retry",
                },
            )
            assert refused.structured_content["error"] == "task_exists"

        async with Client(narrow) as client:
            hidden = await client.call_tool(
                "agrag_get_task", {"task_name": "attributed"}
            )
            untouched = await client.call_tool(
                "agrag_get_task", {"task_name": "contested"}
            )

        assert hidden.structured_content["found"] is False
        assert untouched.structured_content["found"] is True

    async def test_task_from_a_read_decision_and_event_hides_from_narrow_scope(
        self, evidence_env: EvidenceEnv, history_identity: tuple[str, str]
    ) -> None:
        """A task made after reading a decision, an event or a task hides.

        The decision and the event rest on a harbor document, which the second
        session never opens itself. Its server is a new one, so the second session
        starts with no reads of its own. The restricted task was made after the
        first session opened the harbor document, and it has no decision or event.
        """
        project_id, agent_id = history_identity
        shared_settings = {
            "project_id": project_id,
            "agent_id": agent_id,
            "read_only": False,
        }
        wide_settings = McpServerSettings(
            scope_document_keys=f"{evidence_env.keep},{evidence_env.harbor}",
            **shared_settings,
        )
        narrow = build_server(
            evidence_env.store,
            BagOfWordsEmbedder(),
            McpServerSettings(scope_document_keys=evidence_env.keep, **shared_settings),
        )
        start = HARBOR_TEXT.index(HARBOR_SENTENCE)
        harbor_id = span_evidence_id(
            evidence_env.harbor, HARBOR_TEXT, start, start + len(HARBOR_SENTENCE)
        )
        async with Client(
            build_server(evidence_env.store, BagOfWordsEmbedder(), wide_settings)
        ) as client:
            await client.call_tool(
                "agrag_create_task",
                {
                    "task_name": "source",
                    "goal": "Log the harbor",
                    "request_id": "source-create",
                },
            )
            opened = await client.call_tool("agrag_open", {"ids": [harbor_id]})
            printed = re.findall(r"ev1:[^\s\]]+", text_of(opened))
            assert printed, text_of(opened)
            restricted = await client.call_tool(
                "agrag_create_task",
                {
                    "task_name": "restricted",
                    "goal": "Keep the harbor log",
                    "request_id": "restricted-create",
                },
            )
            assert restricted.structured_content["recorded"] is True
            noted = await client.call_tool(
                "agrag_record_event",
                {
                    "task_name": "source",
                    "kind": "note",
                    "payload": "Logged the harbor",
                    "request_id": "source-note",
                },
            )
            sequence = noted.structured_content["event"]["sequence"]
            decided = await client.call_tool(
                "agrag_record_decision",
                {
                    "task_name": "source",
                    "choice_key": "harbor-log",
                    "conclusion": "Keep the harbor log.",
                    "rationale": "The harbor log says so.",
                    "supports": [{"evidence_id": printed[0]}],
                    "request_id": "source-decision",
                    "assumptions": [],
                    "open_questions": [],
                },
            )
            decision_id = decided.structured_content["decision"]["id"]

        async with Client(
            build_server(evidence_env.store, BagOfWordsEmbedder(), wide_settings)
        ) as client:
            read = await client.call_tool(
                "agrag_get_decision", {"decision_id": decision_id}
            )
            assert read.structured_content["found"] is True
            fetched = await client.call_tool(
                "agrag_fetch_event", {"task_name": "source", "sequence": sequence}
            )
            assert fetched.structured_content["found"] is True
            created = await client.call_tool(
                "agrag_create_task",
                {
                    "task_name": "derived",
                    "goal": "Act on the harbor log",
                    "request_id": "derived-create",
                },
            )
            assert created.structured_content["recorded"] is True

        async with Client(narrow) as client:
            hidden = await client.call_tool("agrag_get_task", {"task_name": "derived"})

        assert hidden.structured_content["found"] is False

        async with Client(
            build_server(evidence_env.store, BagOfWordsEmbedder(), wide_settings)
        ) as client:
            seen = await client.call_tool("agrag_get_task", {"task_name": "restricted"})
            assert seen.structured_content["found"] is True
            derived = await client.call_tool(
                "agrag_create_task",
                {
                    "task_name": "derived-from-task",
                    "goal": "Act on the restricted task",
                    "request_id": "derived-from-task-create",
                },
            )
            assert derived.structured_content["recorded"] is True

        async with Client(narrow) as client:
            hidden_from_task = await client.call_tool(
                "agrag_get_task", {"task_name": "derived-from-task"}
            )

        assert hidden_from_task.structured_content["found"] is False

    @pytest.mark.parametrize("read", ["task", "decision"])
    async def test_task_from_a_deleted_source_hides_from_narrow_scope(
        self,
        evidence_env: EvidenceEnv,
        history_identity: tuple[str, str],
        read: str,
    ) -> None:
        """A task written after its source was deleted still hides.

        The session reads a task or a decision that rests on a harbor document,
        another session deletes the source task, and the first session then
        creates a task.
        """
        project_id, agent_id = history_identity
        shared = {"project_id": project_id, "agent_id": agent_id, "read_only": False}
        wide = McpServerSettings(
            scope_document_keys=f"{evidence_env.keep},{evidence_env.harbor}", **shared
        )
        narrow = McpServerSettings(scope_document_keys=evidence_env.keep, **shared)

        def client_for(settings: McpServerSettings) -> Client:
            server = build_server(evidence_env.store, BagOfWordsEmbedder(), settings)
            return Client(server)

        start = HARBOR_TEXT.index(HARBOR_SENTENCE)
        harbor_id = span_evidence_id(
            evidence_env.harbor, HARBOR_TEXT, start, start + len(HARBOR_SENTENCE)
        )
        async with client_for(wide) as client:
            await client.call_tool(
                "agrag_create_task",
                {
                    "task_name": "source",
                    "goal": "Log the harbor",
                    "request_id": "source-create",
                },
            )
            opened = await client.call_tool("agrag_open", {"ids": [harbor_id]})
            printed = re.findall(r"ev1:[^\s\]]+", text_of(opened))
            decided = await client.call_tool(
                "agrag_record_decision",
                {
                    "task_name": "source",
                    "choice_key": "harbor-log",
                    "conclusion": "Keep the harbor log.",
                    "rationale": "The harbor log says so.",
                    "supports": [{"evidence_id": printed[0]}],
                    "request_id": "source-decision",
                    "assumptions": [],
                    "open_questions": [],
                },
            )
            decision_id = decided.structured_content["decision"]["id"]

        async with client_for(wide) as reader:
            if read == "task":
                seen = await reader.call_tool("agrag_get_task", {"task_name": "source"})
            else:
                seen = await reader.call_tool(
                    "agrag_get_decision", {"decision_id": decision_id}
                )
            assert seen.structured_content["found"] is True

            async with client_for(wide) as deleter:
                arguments = {"task_name": "source", "request_id": "source-delete"}
                preview = await deleter.call_tool("agrag_delete_task", arguments)
                token = preview.structured_content["confirmation_token"]
                removed = await deleter.call_tool(
                    "agrag_delete_task", {**arguments, "confirmation_token": token}
                )
                assert removed.structured_content["recorded"] is True

            created = await reader.call_tool(
                "agrag_create_task",
                {
                    "task_name": "derived",
                    "goal": "Act on the harbor log",
                    "request_id": "derived-create",
                },
            )
            assert created.structured_content["recorded"] is True

        async with client_for(narrow) as client:
            hidden = await client.call_tool("agrag_get_task", {"task_name": "derived"})

        assert hidden.structured_content["found"] is False

    async def test_task_from_an_entity_row_of_two_documents_hides_from_one(
        self, mill: tuple[GraphStore, Graph]
    ) -> None:
        """An entity described by two documents shows both to the task's readers."""
        store, graph = mill
        await graph.add(
            documents=[
                make_document(key, scripted.LATER[key].text)
                for key in (scripted.PUPILS, scripted.SECRET)
            ]
        )
        project_id = f"mcp-{uuid4().hex}"
        shared = {"project_id": project_id, "agent_id": "agent", "read_only": False}
        both_documents = f"{scripted.PUPILS},{scripted.SECRET}"
        wide = build_server(
            store,
            BagOfWordsEmbedder(),
            McpServerSettings(scope_document_keys=both_documents, **shared),
        )
        narrow = build_server(
            store,
            BagOfWordsEmbedder(),
            McpServerSettings(scope_document_keys=scripted.PUPILS, **shared),
        )
        async with Client(wide) as client:
            await client.call_tool(
                "agrag_create_task",
                {
                    "task_name": "entity-row",
                    "goal": "Check Ana",
                    "request_id": "entity-row-create",
                },
            )
            row = await client.call_tool(
                "agrag_search", {"query": "Ana", "target": "entities"}
            )
            assert "Ana" in text_of(row)
            recorded = await client.call_tool(
                "agrag_record_event",
                {
                    "task_name": "entity-row",
                    "kind": "note",
                    "payload": "Checked Ana",
                    "request_id": "entity-row-note",
                },
            )
            assert recorded.structured_content["recorded"] is True

        async with Client(wide) as client:
            visible = await client.call_tool(
                "agrag_get_task", {"task_name": "entity-row"}
            )
        async with Client(narrow) as client:
            hidden = await client.call_tool(
                "agrag_get_task", {"task_name": "entity-row"}
            )

        assert visible.structured_content["found"] is True
        assert hidden.structured_content["found"] is False


class TestMcpReadOnlyAttribution:
    """A read-only server delivers decisions without saving them to a task."""

    async def test_read_only_decision_read_leaves_saved_ids_unchanged(
        self, evidence_env: EvidenceEnv, history_identity: tuple[str, str]
    ) -> None:
        """Listing a task's decisions in read-only mode writes nothing."""
        project_id, agent_id = history_identity
        writable = McpServerSettings(
            scope_document_keys=evidence_env.keep,
            project_id=project_id,
            agent_id=agent_id,
            read_only=False,
        )
        async with Client(
            build_server(evidence_env.store, BagOfWordsEmbedder(), writable)
        ) as client:
            await client.call_tool(
                "agrag_create_task",
                {
                    "task_name": "reader",
                    "goal": "Review the log",
                    "request_id": "reader-create",
                },
            )
            await client.call_tool(
                "agrag_record_event",
                {
                    "task_name": "reader",
                    "kind": "note",
                    "payload": "Keep the log",
                    "request_id": "reader-note",
                },
            )
            await client.call_tool(
                "agrag_record_decision",
                {
                    "task_name": "reader",
                    "choice_key": "reader-choice",
                    "conclusion": "Keep the log.",
                    "rationale": "The note says so.",
                    "supports": [{"task_name": "reader", "sequence": 1}],
                    "assumptions": [],
                    "open_questions": [],
                    "request_id": "reader-decision",
                },
            )

        read_only = writable.model_copy(update={"read_only": True})
        async with Client(
            build_server(evidence_env.store, BagOfWordsEmbedder(), read_only)
        ) as client:
            listed = await client.call_tool(
                "agrag_list_decisions", {"task_name": "reader"}
            )

        assert listed.structured_content["page"]["decisions"]
        saved = await evidence_env.store.execute_read(
            "MATCH (t:HistoryTask {_agrag_history_record: true, project_id: "
            "$project_id, "
            "name: 'reader'}) RETURN t.read_decision_ids AS ids",
            {"project_id": project_id},
        )
        assert saved[0]["ids"] == []


class TestMcpDestructiveConfirmation:
    """A destructive call changes state only with a current, single-use approval."""

    async def _decision_id(self, client: Client, task_name: str) -> str:
        """Create one task, event and decision as the target of a rejection."""
        await client.call_tool(
            "agrag_create_task",
            {
                "task_name": task_name,
                "goal": "Record a decision to reject",
                "request_id": f"create-{task_name}",
            },
        )
        event = await client.call_tool(
            "agrag_record_event",
            {
                "task_name": task_name,
                "kind": "note",
                "payload": "A note supporting the decision",
                "request_id": f"event-{task_name}",
            },
        )
        decision = await client.call_tool(
            "agrag_record_decision",
            {
                "task_name": task_name,
                "choice_key": f"choice-{task_name}",
                "conclusion": "Keep the note.",
                "rationale": "The note supports the choice.",
                "request_id": f"decision-{task_name}",
                "assumptions": [],
                "open_questions": [],
                "supports": [
                    {
                        "task_name": task_name,
                        "sequence": event.structured_content["event"]["sequence"],
                    }
                ],
            },
        )
        return decision.structured_content["decision"]["id"]

    async def test_token_is_single_use(
        self, evidence_env: EvidenceEnv, history_identity: tuple[str, str]
    ) -> None:
        """The preview changes nothing and its token rejects the decision once."""
        project_id, agent_id = history_identity
        settings = McpServerSettings(
            project_id=project_id, agent_id=agent_id, read_only=False
        )
        server = build_server(evidence_env.store, BagOfWordsEmbedder(), settings)
        async with Client(server) as client:
            decision_id = await self._decision_id(client, "single-use-reject")
            arguments = {
                "decision_id": decision_id,
                "reason": "No longer accepted.",
                "request_id": "single-use-once",
            }
            preview = await client.call_tool("agrag_reject_decision", arguments)
            assert preview.structured_content["preview"]
            token = preview.structured_content["confirmation_token"]
            assert token
            unchanged = await client.call_tool(
                "agrag_get_decision", {"decision_id": decision_id}
            )
            assert unchanged.structured_content["decision"]["state"] == "active"
            applied = await client.call_tool(
                "agrag_reject_decision", {**arguments, "confirmation_token": token}
            )
            assert applied.structured_content["recorded"] is True
            replay = await client.call_tool(
                "agrag_reject_decision", {**arguments, "confirmation_token": token}
            )
            assert replay.is_error is True
            persisted = await client.call_tool(
                "agrag_get_decision", {"decision_id": decision_id}
            )
            assert persisted.structured_content["decision"]["state"] == "rejected"

    async def test_token_is_bound_to_the_arguments(
        self, evidence_env: EvidenceEnv, history_identity: tuple[str, str]
    ) -> None:
        """The original token is refused when a call changes the arguments."""
        project_id, agent_id = history_identity
        settings = McpServerSettings(
            project_id=project_id, agent_id=agent_id, read_only=False
        )
        server = build_server(evidence_env.store, BagOfWordsEmbedder(), settings)
        async with Client(server) as client:
            decision_id = await self._decision_id(client, "bound-reject")
            arguments = {
                "decision_id": decision_id,
                "reason": "No longer accepted.",
                "request_id": "bound-once",
            }
            preview = await client.call_tool("agrag_reject_decision", arguments)
            token = preview.structured_content["confirmation_token"]
            changed = await client.call_tool(
                "agrag_reject_decision",
                {
                    **arguments,
                    "reason": "A different reason",
                    "confirmation_token": token,
                },
            )
            assert changed.is_error is True
            still_active = await client.call_tool(
                "agrag_get_decision", {"decision_id": decision_id}
            )
            assert still_active.structured_content["decision"]["state"] == "active"

    async def test_token_is_refused_after_ten_minutes(
        self,
        evidence_env: EvidenceEnv,
        history_identity: tuple[str, str],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """An approval older than ten minutes cannot perform the action."""
        project_id, agent_id = history_identity
        settings = McpServerSettings(
            project_id=project_id, agent_id=agent_id, read_only=False
        )
        server = build_server(evidence_env.store, BagOfWordsEmbedder(), settings)
        clock = SimpleNamespace(now=1000.0)
        monkeypatch.setattr(
            confirm_module, "time", SimpleNamespace(monotonic=lambda: clock.now)
        )
        async with Client(server) as client:
            decision_id = await self._decision_id(client, "expired-reject")
            arguments = {
                "decision_id": decision_id,
                "reason": "No longer accepted.",
                "request_id": "expired-once",
            }
            preview = await client.call_tool("agrag_reject_decision", arguments)
            token = preview.structured_content["confirmation_token"]
            clock.now += 601.0
            expired = await client.call_tool(
                "agrag_reject_decision", {**arguments, "confirmation_token": token}
            )
            assert expired.is_error is True
            assert (
                await client.call_tool(
                    "agrag_get_decision", {"decision_id": decision_id}
                )
            ).structured_content["decision"]["state"] == "active"

    @pytest.mark.parametrize("mode", ["auto", "legacy"])
    async def test_elicitation_accept_performs_the_action(
        self,
        evidence_env: EvidenceEnv,
        history_identity: tuple[str, str],
        mode: str,
    ) -> None:
        """A client that accepts the prompt performs the action, in either mode."""
        project_id, agent_id = history_identity
        settings = McpServerSettings(
            project_id=project_id, agent_id=agent_id, read_only=False
        )
        server = build_server(evidence_env.store, BagOfWordsEmbedder(), settings)

        async def accept(_context: Any, _params: Any) -> ElicitResult:
            return ElicitResult(action="accept", content={"confirm": True})

        async with Client(server, elicitation_callback=accept, mode=mode) as client:
            decision_id = await self._decision_id(client, "elicited-reject")
            rejected = await client.call_tool(
                "agrag_reject_decision",
                {
                    "decision_id": decision_id,
                    "reason": "No longer accepted.",
                    "request_id": "elicited-reject-once",
                },
            )
            assert rejected.structured_content["recorded"] is True
            persisted = await client.call_tool(
                "agrag_get_decision", {"decision_id": decision_id}
            )
            assert persisted.structured_content["decision"]["state"] == "rejected"

    async def test_elicitation_decline_changes_nothing(
        self, evidence_env: EvidenceEnv, history_identity: tuple[str, str]
    ) -> None:
        """A client that declines the prompt leaves the decision active."""
        project_id, agent_id = history_identity
        settings = McpServerSettings(
            project_id=project_id, agent_id=agent_id, read_only=False
        )
        server = build_server(evidence_env.store, BagOfWordsEmbedder(), settings)

        async def decline(_context: Any, _params: Any) -> ElicitResult:
            return ElicitResult(action="decline")

        async with Client(server, elicitation_callback=decline) as client:
            decision_id = await self._decision_id(client, "declined-reject")
            declined = await client.call_tool(
                "agrag_reject_decision",
                {
                    "decision_id": decision_id,
                    "reason": "No longer accepted.",
                    "request_id": "declined-reject-once",
                },
            )
            assert declined.structured_content["declined"] is True
            persisted = await client.call_tool(
                "agrag_get_decision", {"decision_id": decision_id}
            )
            assert persisted.structured_content["decision"]["state"] == "active"

    async def test_elicitation_answer_cannot_confirm_a_later_revision(
        self, evidence_env: EvidenceEnv, history_identity: tuple[str, str]
    ) -> None:
        """An answer for an earlier prompt cannot approve a changed revision."""
        project_id, agent_id = history_identity
        settings = McpServerSettings(
            project_id=project_id, agent_id=agent_id, read_only=False
        )
        server = build_server(evidence_env.store, BagOfWordsEmbedder(), settings)
        first_prompt_started = asyncio.Event()
        second_prompt_started = asyncio.Event()
        release_second_prompt = asyncio.Event()
        callback_count = 0

        async def answer_prompt(_context: Any, _params: Any) -> ElicitResult:
            nonlocal callback_count
            callback_count += 1
            if callback_count == 1:
                first_prompt_started.set()
                await asyncio.wait_for(second_prompt_started.wait(), timeout=20)
                return ElicitResult(action="accept", content={"confirm": True})
            if callback_count == 2:
                second_prompt_started.set()
                await asyncio.wait_for(release_second_prompt.wait(), timeout=20)
            return ElicitResult(action="decline")

        async with Client(
            server,
            mode="2026-07-28",
            elicitation_callback=answer_prompt,
        ) as client:
            decision_id = await self._decision_id(client, "stale-elicitation")
            arguments = {
                "decision_id": decision_id,
                "reason": "No longer accepted.",
                "request_id": "stale-elicitation-once",
            }
            first_call = asyncio.create_task(
                client.call_tool("agrag_reject_decision", arguments)
            )
            await asyncio.wait_for(first_prompt_started.wait(), timeout=20)
            await evidence_env.store.execute_write(
                "MATCH (d:Decision {id: $decision_id}) "
                "SET d.review_state = 'needs_review'",
                {"decision_id": decision_id},
            )
            second_call = asyncio.create_task(
                client.call_tool("agrag_reject_decision", arguments)
            )
            await asyncio.wait_for(second_prompt_started.wait(), timeout=20)

            await asyncio.wait_for(first_call, timeout=30)
            persisted = await client.call_tool(
                "agrag_get_decision", {"decision_id": decision_id}
            )
            assert persisted.structured_content["decision"]["state"] == "active"

            release_second_prompt.set()
            await asyncio.wait_for(second_call, timeout=30)

    async def test_token_is_refused_when_previewed_state_changes(
        self, evidence_env: EvidenceEnv, history_identity: tuple[str, str]
    ) -> None:
        """A token is refused after the previewed decision changes."""
        project_id, agent_id = history_identity
        settings = McpServerSettings(
            project_id=project_id, agent_id=agent_id, read_only=False
        )
        server = build_server(evidence_env.store, BagOfWordsEmbedder(), settings)
        async with Client(server) as client:
            decision_id = await self._decision_id(client, "changed-reject")
            arguments = {
                "decision_id": decision_id,
                "reason": "No longer accepted.",
                "request_id": "changed-reject-once",
            }
            preview = await client.call_tool("agrag_reject_decision", arguments)
            token = preview.structured_content["confirmation_token"]
            superseded = await client.call_tool(
                "agrag_supersede_decision",
                {
                    "decision_id": decision_id,
                    "conclusion": "Keep the note after review",
                    "rationale": "The note remains relevant.",
                    "reason": "Clarified the decision.",
                    "supports": [{"task_name": "changed-reject", "sequence": 1}],
                    "assumptions": [],
                    "open_questions": [],
                    "request_id": "supersede-before-reject",
                },
            )
            assert superseded.structured_content["recorded"] is True
            changed = await client.call_tool(
                "agrag_reject_decision", {**arguments, "confirmation_token": token}
            )
            assert changed.is_error is True
            persisted = await client.call_tool(
                "agrag_get_decision", {"decision_id": decision_id}
            )
            assert persisted.structured_content["decision"]["state"] == "superseded"


class TestMcpRetentionTools:
    """Event redaction and task deletion ask before changing history."""

    async def test_redact_event_previews_then_applies_with_a_token(
        self, evidence_env: EvidenceEnv, history_identity: tuple[str, str]
    ) -> None:
        """The preview leaves the event intact and the tokened call redacts it."""
        project_id, agent_id = history_identity
        settings = McpServerSettings(
            project_id=project_id, agent_id=agent_id, read_only=False
        )
        server = build_server(evidence_env.store, BagOfWordsEmbedder(), settings)
        async with Client(server) as client:
            await client.call_tool(
                "agrag_create_task",
                {
                    "task_name": "redact-target",
                    "goal": "Hold a redactable event",
                    "request_id": "redact-create",
                },
            )
            event = await client.call_tool(
                "agrag_record_event",
                {
                    "task_name": "redact-target",
                    "kind": "note",
                    "payload": "A secret to remove",
                    "request_id": "redact-event",
                },
            )
            sequence = event.structured_content["event"]["sequence"]
            arguments = {
                "task_name": "redact-target",
                "sequence": sequence,
                "request_id": "redact-once",
            }
            preview = await client.call_tool("agrag_redact_event", arguments)
            token = preview.structured_content["confirmation_token"]
            before = await client.call_tool(
                "agrag_fetch_event",
                {"task_name": "redact-target", "sequence": sequence},
            )
            assert before.structured_content["event"]["payload"] == "A secret to remove"

            applied = await client.call_tool(
                "agrag_redact_event", {**arguments, "confirmation_token": token}
            )
            assert applied.structured_content["recorded"] is True
            after = await client.call_tool(
                "agrag_fetch_event",
                {"task_name": "redact-target", "sequence": sequence},
            )
            assert after.structured_content["event"]["payload"] == "[REDACTED]"

    async def test_delete_task_previews_then_applies_with_a_token(
        self, evidence_env: EvidenceEnv, history_identity: tuple[str, str]
    ) -> None:
        """The preview leaves the task intact and the tokened call deletes it."""
        project_id, agent_id = history_identity
        settings = McpServerSettings(
            project_id=project_id, agent_id=agent_id, read_only=False
        )
        server = build_server(evidence_env.store, BagOfWordsEmbedder(), settings)
        async with Client(server) as client:
            await client.call_tool(
                "agrag_create_task",
                {
                    "task_name": "delete-target",
                    "goal": "Hold an event to delete",
                    "request_id": "delete-create",
                },
            )
            await client.call_tool(
                "agrag_record_event",
                {
                    "task_name": "delete-target",
                    "kind": "note",
                    "payload": "A note to delete",
                    "request_id": "delete-event",
                },
            )
            arguments = {
                "task_name": "delete-target",
                "request_id": "delete-once",
            }
            preview = await client.call_tool("agrag_delete_task", arguments)
            token = preview.structured_content["confirmation_token"]
            before = await client.call_tool(
                "agrag_get_task", {"task_name": "delete-target"}
            )
            assert before.structured_content["found"] is True

            applied = await client.call_tool(
                "agrag_delete_task", {**arguments, "confirmation_token": token}
            )
            assert applied.structured_content["recorded"] is True
            after = await client.call_tool(
                "agrag_get_task", {"task_name": "delete-target"}
            )
            assert after.structured_content["found"] is False
            events = await client.call_tool(
                "agrag_list_events", {"task_name": "delete-target"}
            )
            assert events.structured_content["found"] is False


class TestClientWorkTools:
    """The pending-work tools report correctable errors to the client."""

    async def test_list_does_not_create_indexes(
        self, evidence_env: EvidenceEnv
    ) -> None:
        """Listing pending work leaves missing indexes untouched."""
        store = evidence_env.store
        before = sorted(
            (i.name, i.type, i.labels, i.properties) for i in await store.list_indexes()
        )
        if isinstance(store, FalkorDBGraphStore):
            await store.execute_write(
                f"DROP FULLTEXT INDEX FOR (n:{CHUNK_LABEL}) "
                f"ON (n.{FULLTEXT_COPY_PREFIX}heading_text)"
            )
        else:
            await store.execute_write(
                "DROP INDEX "
                f"{fulltext_index_name(CHUNK_LABEL, CHUNK_FULLTEXT_PROPERTIES)} "
                "IF EXISTS"
            )
        # FalkorDB lists the old and the rebuilt index until the drop finishes.
        await await_indexes(store)
        after = sorted(
            (i.name, i.type, i.labels, i.properties) for i in await store.list_indexes()
        )
        assert before != after
        server = build_server(store, BagOfWordsEmbedder(), McpServerSettings())
        async with Client(server) as client:
            result = await client.call_tool(
                "agrag_list_pending_work", {"kind": "extraction"}
            )
        assert result.is_error is False
        assert after == sorted(
            (i.name, i.type, i.labels, i.properties) for i in await store.list_indexes()
        )

    async def test_list_respects_request_deadline(
        self, evidence_env: EvidenceEnv, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A slow schema read cannot hold the client past the deadline."""
        original = evidence_env.store.execute_read

        async def slow_read(*args: Any, **kwargs: Any) -> Any:
            await asyncio.sleep(0.2)
            return await original(*args, **kwargs)

        monkeypatch.setattr(evidence_env.store, "execute_read", slow_read)
        settings = McpServerSettings(request_deadline_seconds=0.05)
        server = build_server(evidence_env.store, BagOfWordsEmbedder(), settings)
        async with Client(server) as client:
            result = await client.call_tool(
                "agrag_list_pending_work", {"kind": "extraction"}
            )
        assert result.is_error is True
        assert "deadline" in str(result.content)

    async def test_list_refuses_unknown_kind(self, evidence_env: EvidenceEnv) -> None:
        """An unknown kind names the kinds the tool accepts."""
        server = build_server(
            evidence_env.store, BagOfWordsEmbedder(), McpServerSettings()
        )
        async with Client(server) as client:
            result = await client.call_tool(
                "agrag_list_pending_work", {"kind": "not_a_kind"}
            )
        assert result.is_error is True
        text = " ".join(
            block.text for block in result.content if isinstance(block, TextContent)
        )
        assert "extraction" in text
        assert "community_report" in text

    async def test_submit_refuses_more_than_twenty_results(
        self, evidence_env: EvidenceEnv
    ) -> None:
        """A batch over twenty results names the limit."""
        server = build_server(
            evidence_env.store, BagOfWordsEmbedder(), McpServerSettings()
        )
        results = [
            {"item_id": str(index), "content_version": "v", "output": {}}
            for index in range(21)
        ]
        async with Client(server) as client:
            result = await client.call_tool(
                "agrag_submit_work_results", {"kind": "extraction", "results": results}
            )
        assert result.is_error is True
        text = " ".join(
            block.text for block in result.content if isinstance(block, TextContent)
        )
        assert "20" in text

    async def test_delete_task_token_does_not_delete_a_recreated_task(
        self, evidence_env: EvidenceEnv, history_identity: tuple[str, str]
    ) -> None:
        """A token approved for one task never deletes a later task with its name."""
        project_id, agent_id = history_identity
        settings = McpServerSettings(
            project_id=project_id, agent_id=agent_id, read_only=False
        )
        server = build_server(evidence_env.store, BagOfWordsEmbedder(), settings)
        goal = "Hold the same goal"

        async with Client(server) as client:
            await client.call_tool(
                "agrag_create_task",
                {
                    "task_name": "delete-target",
                    "goal": goal,
                    "request_id": "create-original",
                },
            )
            arguments = {
                "task_name": "delete-target",
                "request_id": "delete-with-token",
            }
            preview = await client.call_tool("agrag_delete_task", arguments)
            token = preview.structured_content["confirmation_token"]

            removal = {
                "task_name": "delete-target",
                "request_id": "remove-original",
            }
            removed = await client.call_tool("agrag_delete_task", removal)
            removed_token = removed.structured_content["confirmation_token"]
            assert (
                await client.call_tool(
                    "agrag_delete_task",
                    {**removal, "confirmation_token": removed_token},
                )
            ).structured_content["recorded"] is True

            await client.call_tool(
                "agrag_create_task",
                {
                    "task_name": "delete-target",
                    "goal": goal,
                    "request_id": "create-replacement",
                },
            )
            reused = await client.call_tool(
                "agrag_delete_task", {**arguments, "confirmation_token": token}
            )
            after = await client.call_tool(
                "agrag_get_task", {"task_name": "delete-target"}
            )

        assert reused.is_error is True
        assert after.structured_content["found"] is True
