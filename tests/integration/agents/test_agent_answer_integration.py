"""Integration coverage for typed, evidence-checked agent answers."""

import importlib.util
import json
import re
from collections.abc import Callable, Sequence
from contextlib import AsyncExitStack
from functools import partial
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import Tracer
from pydantic import PrivateAttr
from pytest import MonkeyPatch

from agrag.agents.build import build_agent
from agrag.agents.settings import AgentLLMSettings, AgentSettings
from agrag.common.data_models.agent_answer import AgentAnswer
from agrag.common.data_models.graph_schema import GraphSchema
from agrag.common.data_models.task import EventKind
from agrag.embedding.base import Embedder
from agrag.evidence import EvidenceReader
from agrag.graphdb.base import GraphStore
from agrag.history import ConversationHistory
from tests.integration._backend import build_test_store, isolated_test_store
from tests.integration._schema_fixtures import publish_fixture_schema
from tests.integration.retrieval.evidence._corpus import (
    KEEP_TEXT,
    BagOfWordsEmbedder,
    make_document,
    span_evidence_id,
)
from tests.integration.retrieval.evidence._scripted import (
    NEIGHBOURS,
    NOTES,
    open_mill,
)
from tests.integration.retrieval.evidence.conftest import EvidenceEnv


neo4j_missing = importlib.util.find_spec("neo4j") is None

_AGENT_SCHEMA = GraphSchema(name="agent-answer", version="1", entities=[], relations=[])


class _FinalModel(BaseChatModel):
    """Return one structured final answer through the agent tool contract."""

    answer: AgentAnswer | None
    repair_answer: AgentAnswer | None = None
    fetch_ids: list[str] = []
    search_args: list[dict[str, Any]] = []
    answer_for_reply: Callable[[str], AgentAnswer] | None = None
    calls: int = 0
    _tool_name: str = PrivateAttr(default="AgentAnswer")

    @property
    def _llm_type(self) -> str:
        """Return the scripted model type."""
        return "scripted"

    def bind_tools(self, tools: Any, **kwargs: Any) -> "_FinalModel":
        """Return the structured-output tool call requested by the agent."""
        schema = tools[-1]
        if isinstance(schema, dict):
            self._tool_name = schema.get("function", {}).get("name", "AgentAnswer")
        else:
            self._tool_name = schema.name
        return self

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: Any = None,
        run_manager: Any = None,
        **kwargs: Any,
    ) -> ChatResult:
        """Return the typed answer as a tool call."""
        scripted = [("agrag_search", args) for args in self.search_args]
        if self.fetch_ids:
            scripted.append(("agrag_open", {"ids": self.fetch_ids}))
        if self.calls < len(scripted):
            name, args = scripted[self.calls]
            self.calls += 1
            call = {"name": name, "args": args, "id": f"scripted-{self.calls}"}
            return ChatResult(
                generations=[
                    ChatGeneration(message=AIMessage(content="", tool_calls=[call]))
                ]
            )
        answer = self.repair_answer if self.calls > len(scripted) else self.answer
        if self.answer_for_reply is not None:
            answer = self.answer_for_reply(_last_tool_text(messages))
        self.calls += 1
        if answer is None:
            return ChatResult(
                generations=[ChatGeneration(message=AIMessage(content="Plain text."))]
            )
        return ChatResult(
            generations=[
                ChatGeneration(
                    message=AIMessage(
                        content="",
                        tool_calls=[
                            {
                                "name": self._tool_name,
                                "args": answer.model_dump(),
                                "id": "final-answer",
                            }
                        ],
                    )
                )
            ]
        )


class _BudgetModel(BaseChatModel):
    """Request the search tool while it is offered, then answer structurally.

    Once the search tool is no longer offered, the model returns the
    structured answer.
    """

    answer: AgentAnswer
    calls: int = 0
    _search_offered: bool = PrivateAttr(default=False)

    @property
    def _llm_type(self) -> str:
        """Return the scripted model type."""
        return "scripted"

    def bind_tools(self, tools: Any, **kwargs: Any) -> "_BudgetModel":
        """Remember whether the search tool is offered in this model call."""
        names = [
            tool["function"]["name"] if isinstance(tool, dict) else tool.name
            for tool in tools
        ]
        self._search_offered = "agrag_search" in names
        return self

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: Any = None,
        run_manager: Any = None,
        **kwargs: Any,
    ) -> ChatResult:
        """Request a search or the final structured answer."""
        self.calls += 1
        if self._search_offered:
            call = {
                "name": "agrag_search",
                "args": {"query": "aspirin"},
                "id": f"search-{self.calls}",
            }
        else:
            call = {
                "name": "AgentAnswer",
                "args": self.answer.model_dump(),
                "id": "final-answer",
            }
        return ChatResult(
            generations=[
                ChatGeneration(message=AIMessage(content="", tool_calls=[call]))
            ]
        )


class _ConstantVectorEmbedder(Embedder):
    """Embedder used when the answer requires no document search."""

    model = "answer-test"

    async def dimensions(self) -> int:
        """Return the vector size."""
        return 2

    async def embed(self, texts: Sequence[str]) -> list[list[float]]:
        """Return one fixed vector per input."""
        return [[0.0, 1.0] for _ in texts]


def _last_tool_text(messages: list[BaseMessage]) -> str:
    """Return the text of the last tool reply the model received."""
    replies = [message for message in messages if isinstance(message, ToolMessage)]
    return str(replies[-1].content)


async def _graph_size(store: GraphStore) -> tuple[int, int]:
    """Return the number of nodes and of relationships in the graph."""
    [nodes] = await store.execute_read("MATCH (n) RETURN count(n) AS total")
    [relations] = await store.execute_read("MATCH ()-[r]->() RETURN count(r) AS total")
    return nodes["total"], relations["total"]


def _build_agent_with_model(
    monkeypatch: MonkeyPatch,
    store: GraphStore,
    project_id: str,
    model: _FinalModel,
    settings: AgentSettings | None = None,
    *,
    scope: frozenset[str] = frozenset(),
    tracer: Tracer | None = None,
    embedder: Embedder | None = None,
) -> Any:
    """Build an agent with the supplied model."""
    monkeypatch.setattr(
        "agrag.agents.build.build_chat_model", lambda _config, **_: model
    )
    return build_agent(
        graph_store=store,
        embedder=embedder or _ConstantVectorEmbedder(),
        scope=scope,
        project_id=project_id,
        agent_id="answer-test",
        llm_settings=AgentLLMSettings(
            clients=[{"name": "test", "provider": "openai-generic", "model": "test"}]
        ),
        agent_settings=settings or AgentSettings(),
        tracer=tracer,
    )


async def _delete_project_history(store: GraphStore, project_id: str) -> None:
    """Delete task history rows created by this test."""
    params = {"project_id": project_id}
    await store.execute_write(
        "MATCH (t:HistoryTask {project_id: $project_id}) "
        "OPTIONAL MATCH (t)-[:HAS_EVENT|HAS_STEP]->(child) DETACH DELETE child, t",
        params,
    )
    await store.execute_write(
        "MATCH (r:HistoryRequest {project_id: $project_id}) DETACH DELETE r", params
    )
    await store.execute_write(
        "MATCH (p:HistoryProject {project_id: $project_id}) DETACH DELETE p", params
    )


@pytest.mark.skipif(neo4j_missing, reason="neo4j extra not installed")
class TestAgentAnswerIntegration:
    """Final status comes from the answer schema, not its wording."""

    async def test_validated_answer_renders_sources_after_repair(
        self, monkeypatch: MonkeyPatch, evidence_env: EvidenceEnv, tmp_path: Path
    ) -> None:
        """The real agent fetches, repairs, then links validated contained spans."""
        env = evidence_env
        text = KEEP_TEXT + "\nCitation edition."
        await env.graph.add(
            documents=[
                make_document(env.keep, text).model_copy(
                    update={
                        "title": "Privacy notice",
                        "uri": "https://example.org/privacy",
                    }
                )
            ]
        )
        parent = span_evidence_id(env.keep, text, 0, 30)
        narrower = span_evidence_id(env.keep, text, 0, 10)
        unfetched = span_evidence_id(env.keep, text, 0, 40)
        final_text = f"Claim [{narrower}; {parent}]. Unverified [{unfetched}]."
        model = _FinalModel(
            fetch_ids=[parent],
            answer=AgentAnswer(
                answer=f"Claim [{unfetched}].",
                support_status="supported",
                citations=[unfetched],
            ),
            repair_answer=AgentAnswer(
                answer=final_text, support_status="supported", citations=[narrower]
            ),
        )
        project_id = f"citation-answer-{uuid4().hex}"
        exporter = InMemorySpanExporter()
        provider = TracerProvider()
        provider.add_span_processor(SimpleSpanProcessor(exporter))
        tracer = provider.get_tracer(__name__)
        async with AsyncExitStack() as cleanup:
            cleanup.callback(provider.shutdown)
            traced_store = build_test_store(tracer=tracer)
            cleanup.push_async_callback(traced_store.close)
            await traced_store.connect()
            cleanup.push_async_callback(_delete_project_history, env.store, project_id)
            result = await _build_agent_with_model(
                monkeypatch,
                traced_store,
                project_id,
                model,
                scope=frozenset({env.keep}),
                tracer=tracer,
            ).ainvoke({"task_name": "source-citations", "question": "Cite the source."})

            assert result["answer"] == (
                "Claim [[1]](https://example.org/privacy). "
                f"Unverified [{unfetched}]."
                "\n\n### Sources\n\n"
                "[1] [Privacy notice](https://example.org/privacy)"
            )
            assert result["status"] == "partial"
            assert result["invalid_citations"] == [unfetched]
            assert [source.evidence_id for source in result["citations"]] == [parent]
            assert result["citations"][0].text == text[:30]
            opened = [
                message
                for message in result["messages"]
                if isinstance(message, ToolMessage) and message.name == "agrag_open"
            ]
            assert len(opened) == 1
            spans = exporter.get_finished_spans()
            tool_span_ids = {
                context.span_id
                for span in spans
                if span.attributes
                and span.attributes.get("openinference.span.kind") == "TOOL"
                and (context := span.get_span_context()) is not None
            }
            assert any(
                span.name == "agrag.graphdb.execute_read"
                and span.parent is not None
                and span.parent.span_id in tool_span_ids
                for span in spans
            )
            (tmp_path / "agent-citations.json").write_text(
                json.dumps(
                    {
                        "answer": result["answer"],
                        "status": result["status"],
                        "invalid_citations": result["invalid_citations"],
                        "citations": [
                            item.model_dump(mode="json") for item in result["citations"]
                        ],
                    },
                    indent=2,
                )
            )

    async def test_insufficient_evidence_status_is_structured(
        self, monkeypatch: MonkeyPatch
    ) -> None:
        """A clear answer remains insufficient when the model says so."""
        store = build_test_store()
        await store.connect()
        await publish_fixture_schema(store, _AGENT_SCHEMA)
        project_id = f"answer-{uuid4().hex}"
        task_name = f"task-{uuid4().hex}"
        history = ConversationHistory(
            store, project_id=project_id, agent_id="answer-test"
        )
        try:
            model = _FinalModel(
                answer=AgentAnswer(
                    answer="I cannot establish the date from available sources.",
                    support_status="insufficient_evidence",
                    citations=[],
                )
            )
            result = await _build_agent_with_model(
                monkeypatch, store, project_id, model
            ).ainvoke({"task_name": task_name, "question": "What is the date?"})

            assert result["status"] == "insufficient_evidence"
            assert result["answer"].startswith("I cannot establish")
            events = await history.list_events(task_name, limit=20)
            assert any(event.kind is EventKind.MESSAGE for event in events.events)
        finally:
            await _delete_project_history(store, project_id)
            await store.close()

    async def test_missing_structured_answer_is_partial(
        self, monkeypatch: MonkeyPatch
    ) -> None:
        """Plain text without the answer schema is not accepted as a final answer."""
        store = build_test_store()
        await store.connect()
        await publish_fixture_schema(store, _AGENT_SCHEMA)
        project_id = f"answer-missing-{uuid4().hex}"
        task_name = f"task-{uuid4().hex}"
        try:
            result = await _build_agent_with_model(
                monkeypatch,
                store,
                project_id,
                _FinalModel(answer=None),
                AgentSettings(recursion_limit=4),
            ).ainvoke({"task_name": task_name, "question": "What is the date?"})

            assert result["status"] == "partial"
            assert result["answer"] == ""
        finally:
            await _delete_project_history(store, project_id)
            await store.close()

    async def test_grouped_and_malformed_citations_are_repaired_once(
        self, monkeypatch: MonkeyPatch
    ) -> None:
        """An invalid grouped citation set gets one structured repair attempt."""
        store = build_test_store()
        await store.connect()
        await publish_fixture_schema(store, _AGENT_SCHEMA)
        project_id = f"answer-repair-{uuid4().hex}"
        task_name = f"task-{uuid4().hex}"
        first_id = f"ev1:s:{uuid4()}:0123456789abcdef:1-2"
        second_id = f"ev1:s:{uuid4()}:fedcba9876543210:3-4"
        model = _FinalModel(
            answer=AgentAnswer(
                answer=f"Claim [{first_id}, {second_id}] and [ev1:s:invalid].",
                support_status="supported",
                citations=[first_id, second_id, "ev1:s:invalid"],
            ),
            repair_answer=AgentAnswer(
                answer="I removed the unsupported citations.",
                support_status="supported",
                citations=[],
            ),
        )
        try:
            result = await _build_agent_with_model(
                monkeypatch, store, project_id, model
            ).ainvoke({"task_name": task_name, "question": "Answer with citations."})

            assert result["status"] == "answered"
            assert result["answer"] == "I removed the unsupported citations."
            assert result["invalid_citations"] == []
            assert model.calls == 2
        finally:
            await _delete_project_history(store, project_id)
            await store.close()

    async def test_spent_budget_ends_with_an_answer(
        self, monkeypatch: MonkeyPatch
    ) -> None:
        """A spent tool budget still ends the run with an answer."""
        store = build_test_store()
        await store.connect()
        await publish_fixture_schema(store, _AGENT_SCHEMA)
        project_id = f"budget-answer-{uuid4().hex}"
        model = _BudgetModel(
            answer=AgentAnswer(
                answer="Aspirin is effective for headaches.",
                support_status="insufficient_evidence",
                citations=[],
            )
        )
        try:
            result = await _build_agent_with_model(
                monkeypatch,
                store,
                project_id,
                model,
                AgentSettings(max_tool_calls=2),
                scope=frozenset({"budget-scope"}),
            ).ainvoke({"task_name": f"task-{uuid4().hex}", "question": "Headaches?"})

            assert result["status"] == "budget_exhausted"
            assert result["answer"].startswith("Aspirin is effective")
        finally:
            await _delete_project_history(store, project_id)
            await store.close()

    async def test_refused_cursor_comes_back_as_text_and_the_agent_recovers(
        self, monkeypatch: MonkeyPatch
    ) -> None:
        """A refused cursor is the tool text, and a retry without it answers."""
        store = build_test_store()
        await store.connect()
        await publish_fixture_schema(store, _AGENT_SCHEMA)
        project_id = f"cursor-answer-{uuid4().hex}"
        model = _FinalModel(
            search_args=[
                {"query": "aspirin", "cursor": "not-a-cursor"},
                {"query": "aspirin"},
            ],
            answer=AgentAnswer(
                answer="Nothing was found.",
                support_status="insufficient_evidence",
                citations=[],
            ),
        )
        try:
            result = await _build_agent_with_model(
                monkeypatch,
                store,
                project_id,
                model,
                scope=frozenset({"cursor-scope"}),
            ).ainvoke({"task_name": f"task-{uuid4().hex}", "question": "Aspirin?"})

            searches = [
                message
                for message in result["messages"]
                if isinstance(message, ToolMessage) and message.name == "agrag_search"
            ]
            assert [message.status for message in searches] == ["success", "success"]
            assert "Give the cursor alone" in searches[0].content
            assert result["status"] == "insufficient_evidence"
        finally:
            await _delete_project_history(store, project_id)
            await store.close()

    async def test_run_without_task_name_answers_and_writes_nothing(
        self, monkeypatch: MonkeyPatch, evidence_env: EvidenceEnv
    ) -> None:
        """A run without a task name cites a read source and writes nothing."""
        env = evidence_env
        parent = span_evidence_id(env.keep, KEEP_TEXT, 0, 30)
        model = _FinalModel(
            fetch_ids=[parent],
            answer=AgentAnswer(
                answer=f"Claim [{parent}].",
                support_status="supported",
                citations=[parent],
            ),
        )
        before = await _graph_size(env.store)
        result = await _build_agent_with_model(
            monkeypatch,
            env.store,
            f"no-task-{uuid4().hex}",
            model,
            scope=frozenset({env.keep}),
        ).ainvoke({"question": "What is claimed?"})
        after = await _graph_size(env.store)

        assert result["task"] is None
        assert result["status"] == "answered"
        assert result["invalid_citations"] == []
        assert [item.evidence_id for item in result["citations"]] == [parent]
        assert after == before

    async def test_source_handle_from_a_search_reply_is_cited_without_opening(
        self, monkeypatch: MonkeyPatch
    ) -> None:
        """An S id from a search reply comes back as its ev1 id and original words."""

        def cite_first_source(reply: str) -> AgentAnswer:
            """Cite the source handle of the NEIGHBOUR_OF row."""
            line = next(line for line in reply.splitlines() if "NEIGHBOUR_OF" in line)
            handle = re.search(r"\bS\d+[a-z]*\b", line)
            assert handle is not None
            return AgentAnswer(
                answer=f"Ada Brook and Ren Hale are neighbours [{handle.group()}].",
                support_status="supported",
                citations=[],
            )

        model = _FinalModel(
            search_args=[{"query": "Ada Brook neighbours"}],
            answer=None,
            answer_for_reply=cite_first_source,
        )
        async with isolated_test_store() as (store, _environment):
            await open_mill(store)
            result = await _build_agent_with_model(
                monkeypatch,
                store,
                f"handle-answer-{uuid4().hex}",
                model,
                scope=frozenset({NOTES}),
                embedder=BagOfWordsEmbedder(),
            ).ainvoke({"task_name": f"task-{uuid4().hex}", "question": "Neighbours?"})

        [source] = result["citations"]
        assert source.evidence_id.startswith("ev1:s:")
        assert source.text == NEIGHBOURS
        assert result["status"] == "answered"
        assert result["invalid_citations"] == []
        assert re.search(r"\bS\d", result["answer"]) is None
        assert not any(
            isinstance(message, ToolMessage) and message.name == "agrag_open"
            for message in result["messages"]
        )

    async def test_handle_cut_from_a_reply_is_reported_invalid(
        self, monkeypatch: MonkeyPatch
    ) -> None:
        """A handle that no tool reply showed is not a citation."""
        monkeypatch.setattr(
            "agrag.agents.tools.reading.EvidenceReader",
            partial(EvidenceReader, reply_bytes=1700),
        )
        cited: list[str] = []

        def cite_cut_source(reply: str) -> AgentAnswer:
            """Cite the source handle that follows the last one in the reply."""
            handles = re.findall(r"\bS(\d+)([a-z]+)\b", reply)
            number, tag = max(handles, key=lambda handle: int(handle[0]))
            cited.append(f"S{int(number) + 1}{tag}")
            return AgentAnswer(
                answer=f"Claim [{cited[0]}].",
                support_status="supported",
                citations=[],
            )

        model = _FinalModel(
            search_args=[{"query": "Ada Brook neighbours"}],
            answer=None,
            answer_for_reply=cite_cut_source,
        )
        async with isolated_test_store() as (store, _environment):
            await open_mill(store)
            result = await _build_agent_with_model(
                monkeypatch,
                store,
                f"cut-handle-{uuid4().hex}",
                model,
                AgentSettings(max_tool_calls=1),
                scope=frozenset({NOTES}),
                embedder=BagOfWordsEmbedder(),
            ).ainvoke({"question": "Neighbours?"})

        assert result["invalid_citations"] == [f"[{cited[0]}]"]
        assert result["citations"] == []

    async def test_entity_id_citation_gets_one_repair_then_is_reported_invalid(
        self, monkeypatch: MonkeyPatch
    ) -> None:
        """An E id is not a citation, so one repair runs and the id is reported."""
        store = build_test_store()
        await store.connect()
        await publish_fixture_schema(store, _AGENT_SCHEMA)
        project_id = f"entity-citation-{uuid4().hex}"
        model = _FinalModel(
            answer=AgentAnswer(
                answer="Claim [E4].", support_status="supported", citations=[]
            ),
            repair_answer=AgentAnswer(
                answer="Claim [E4] again.", support_status="supported", citations=[]
            ),
        )
        try:
            result = await _build_agent_with_model(
                monkeypatch, store, project_id, model
            ).ainvoke({"task_name": f"task-{uuid4().hex}", "question": "Claim?"})

            assert model.calls == 2
            assert result["status"] == "partial"
            assert result["invalid_citations"] == ["[E4]"]
        finally:
            await _delete_project_history(store, project_id)
            await store.close()
