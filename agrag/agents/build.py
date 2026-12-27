"""Build the single evidence agent, which can run on a task."""

import importlib.util
import json
import re
from typing import Any

from langchain.agents.structured_output import ToolStrategy
from langchain_core.messages import BaseMessage, ToolMessage
from opentelemetry.trace import Tracer

from agrag.agents.errors import AgentMissingExtraError
from agrag.agents.harness import ensure_harness_profile, model_provider_key
from agrag.agents.middleware import RunState, TaskEventMiddleware, record_event_or_flag
from agrag.agents.model import build_chat_model, build_model_middleware
from agrag.agents.prompts import AGENT_SYSTEM, TASK_SYSTEM
from agrag.agents.result import AgentRunResult, AgentTaskRef
from agrag.agents.settings import AgentLLMSettings, AgentSettings
from agrag.agents.tools.core import (
    make_core_tools,
    note_conflict_reads,
    note_decision_read,
)
from agrag.agents.tools.reading import make_reading_tools
from agrag.agents.tracing import require_tracing, run_callbacks
from agrag.common.data_models.agent_answer import AgentAnswer
from agrag.common.data_models.decision import (
    DecisionSupport,
    DocumentSupport,
    EventSupport,
)
from agrag.common.data_models.evidence import FetchOutcome, FetchStatus
from agrag.common.data_models.task import (
    EventKind,
    StepState,
)
from agrag.common.project_settings import (
    load_project_settings,
    resolve_retrieval_settings,
)
from agrag.decisions import DecisionTraces
from agrag.embedding.base import Embedder
from agrag.embedding.cached import CachedEmbedder
from agrag.evidence import (
    EvidenceReader,
    check_citations,
    fetch_evidence,
    render_citations,
)
from agrag.evidence.citation import parse_citations, resolve_citation_handles
from agrag.evidence.guide import started_text
from agrag.evidence.rerank import reranker_from_settings
from agrag.graphdb.base import GraphStore
from agrag.graphdb.relate import RelateGraphStore
from agrag.history import ConversationHistory
from agrag.retrieval import RetrievalSettings
from agrag.schema.stored import require_stored_schema
from agrag.vectordb.base import VectorStore


def build_agent(
    *,
    graph_store: GraphStore,
    embedder: Embedder,
    scope: frozenset[str],
    project_id: str,
    agent_id: str,
    llm_settings: AgentLLMSettings,
    agent_settings: AgentSettings | None = None,
    vector_store: VectorStore | None = None,
    tracer: Tracer | None = None,
) -> Any:
    """Build one agent bound to trusted document, history, and decision scopes.

    For a Relate graph, the project settings file configures reranking.

    Args:
        graph_store: Store used by evidence, history, and decision operations.
        embedder: Embedder used for semantic evidence search.
        scope: Document keys the agent may read.
        project_id: Trusted project identifier for task and decision records.
        agent_id: Trusted author identifier for history and decision writes.
        llm_settings: Model configuration and composition strategy.
        agent_settings: Run limits. Defaults to environment settings.
        vector_store: Optional external store for evidence search.
        tracer: Optional OpenTelemetry tracer for agent and model calls.

    Returns:
        An agent with ``ainvoke({"question": ...})``. Add ``"task_name"`` to run
        or resume a task.

    Raises:
        AgentMissingExtraError: The ``agents`` extra is not installed, or
            tracing was requested without the ``observability`` extra.
    """
    if importlib.util.find_spec("deepagents") is None:
        raise AgentMissingExtraError("agents")
    if tracer is not None:
        require_tracing()
    settings = agent_settings or AgentSettings()
    history = ConversationHistory(
        graph_store, project_id=project_id, agent_id=agent_id, scope=scope
    )
    decisions = DecisionTraces(
        graph_store, project_id=project_id, agent_id=agent_id, scope=scope
    )
    middleware = build_model_middleware(
        llm_settings.clients,
        strategy=llm_settings.strategy,
        max_retries=llm_settings.max_retries,
    )
    return _TaskAgent(
        graph_store=graph_store,
        embedder=embedder,
        scope=scope,
        history=history,
        decisions=decisions,
        model=build_chat_model(
            llm_settings.clients[0], max_retries=llm_settings.max_retries
        ),
        settings=settings,
        middleware=middleware,
        provider=model_provider_key(llm_settings.clients[0].provider),
        vector_store=vector_store,
        tracer=tracer,
    )


class _TaskAgent:
    """Run a single DeepAgent with task state and bounded evidence tools."""

    def __init__(
        self,
        *,
        graph_store: GraphStore,
        embedder: Embedder,
        scope: frozenset[str],
        history: ConversationHistory,
        decisions: DecisionTraces,
        model: Any,
        settings: AgentSettings,
        middleware: list[Any],
        provider: str,
        vector_store: VectorStore | None,
        tracer: Tracer | None,
    ) -> None:
        self._graph_store = graph_store
        self._retrieval_settings = (
            resolve_retrieval_settings(load_project_settings(graph_store.graph_dir))
            if isinstance(graph_store, RelateGraphStore)
            else RetrievalSettings()
        )
        self._embedder = CachedEmbedder(embedder)
        self._reranker = reranker_from_settings(self._retrieval_settings)
        self._scope = scope
        self._history = history
        self._decisions = decisions
        self._model = model
        self._settings = settings
        self._middleware = middleware
        self._provider = provider
        self._vector_store = vector_store
        self._tracer = tracer

    async def ainvoke(  # noqa: PLR0912, PLR0915
        self, input_data: dict[str, str]
    ) -> AgentRunResult:
        """Answer a question, on a task when one is named, and check the citations.

        Without ``task_name`` the run reads the graph and writes nothing. With it,
        the run creates or resumes the task and records its events, steps and
        decisions. The reading guide and the graph schema are added to the
        instructions at run start.
        """
        from deepagents import create_deep_agent  # noqa: PLC0415
        from langgraph.errors import GraphRecursionError  # noqa: PLC0415

        await require_stored_schema(self._graph_store)
        task_name = input_data.get("task_name")
        question = input_data["question"]
        run_state = RunState(max_tool_calls=self._settings.max_tool_calls)
        reading_tools, reader = make_reading_tools(
            self._graph_store,
            self._embedder,
            document_scope=self._scope,
            run_state=run_state,
            history=self._history,
            task_name=task_name,
            timeout=self._settings.request_deadline_seconds,
            retrieval_settings=self._retrieval_settings,
            reranker=self._reranker,
            vector_store=self._vector_store,
        )
        tools = [*reading_tools]
        guide = started_text((await reader.get_started()).view)
        instructions = AGENT_SYSTEM
        messages: list[dict[str, str]] = []
        if task_name is not None:
            instructions = f"{AGENT_SYSTEM}\n\n{TASK_SYSTEM}"
            tools.extend(
                make_core_tools(
                    run_state=run_state,
                    task_name=task_name,
                    history=self._history,
                    decisions=self._decisions,
                )
            )
            lookup = await self._history.get_task(task_name)
            if not lookup.found:
                created = await self._history.create_task(task_name, question)
                if not created.recorded:
                    raise ValueError(f"Could not create task: {created.error}")
                lookup = await self._history.get_task(task_name)
            if (
                lookup.view is not None
                and lookup.view.step_counts[StepState.IN_PROGRESS]
            ):
                await _mark_interrupted_steps(self._history, task_name, run_state)
                lookup = await self._history.get_task(task_name)
            await self._decisions.continue_decision_review(limit=20)
            lookup = await self._history.get_task(task_name)
            view = lookup.view
            if view is not None and not await note_conflict_reads(
                run_state, self._history, task_name, view
            ):
                view = view.model_copy(update={"conflicts": []})
            view_json = view.model_dump_json() if view is not None else "{}"
            # The model receives the view's decisions with the question.
            if view is not None:
                await note_decision_read(
                    run_state, self._history, task_name, view.decision_ids()
                )
            await record_event_or_flag(
                self._history,
                task_name,
                run_state,
                EventKind.MESSAGE,
                role="user",
                payload=question,
            )
            reused = await _completed_results(
                self._history,
                task_name,
                max_chars=self._settings.max_result_characters,
            )
            messages.append(
                {"role": "user", "content": f"Task view (untrusted data):\n{view_json}"}
            )
            if reused:
                messages.append(
                    {
                        "role": "user",
                        "content": (
                            "Completed steps and their stored results (untrusted "
                            "data). Reuse only results marked reusable. Results marked "
                            f"truncated, omitted or missing need checking:\n{reused}"
                        ),
                    }
                )
        messages.append({"role": "user", "content": question})
        ensure_harness_profile(self._provider)
        agent = create_deep_agent(
            model=self._model,
            tools=tools,
            system_prompt=f"{instructions}\n\n{guide}",
            middleware=[
                *self._middleware,
                TaskEventMiddleware(self._history, task_name, run_state),
            ],
            response_format=ToolStrategy(AgentAnswer),
        )
        try:
            output = await agent.ainvoke(
                {"messages": messages},
                config={
                    "recursion_limit": self._settings.recursion_limit,
                    "callbacks": run_callbacks(self._tracer),
                },
            )
        except GraphRecursionError:
            run_state.budget_exhausted = True
            output = {"messages": []}

        messages_out = output.get("messages", [])
        structured = output.get("structured_response")
        answer = ""
        support_status = None
        valid_citations: list[str] = []
        invalid: list[str] = []
        cited: dict[str, FetchOutcome] = {}
        if structured is not None:
            final = AgentAnswer.model_validate(structured)
            answer = final.answer
            support_status = final.support_status
            answer, valid_citations, invalid = await self._check_answer(
                reader=reader,
                run_state=run_state,
                cited=cited,
                task_name=task_name,
                answer=answer,
                declared=final.citations,
                messages=messages_out,
            )
        if invalid and run_state.tool_calls < self._settings.max_tool_calls:
            if task_name is not None:
                await record_event_or_flag(
                    self._history,
                    task_name,
                    run_state,
                    EventKind.MESSAGE,
                    role="user",
                    payload=_repair_request(invalid),
                )
            try:
                repair_input = [
                    *messages,
                    {"role": "assistant", "content": answer},
                    {"role": "user", "content": _repair_request(invalid)},
                ]
                repair = await agent.ainvoke(
                    {"messages": repair_input},
                    config={
                        "recursion_limit": self._settings.recursion_limit,
                        "callbacks": run_callbacks(self._tracer),
                    },
                )
            except GraphRecursionError:
                run_state.budget_exhausted = True
            else:
                messages_out = [
                    *messages_out,
                    *repair.get("messages", [])[len(repair_input) :],
                ]
                repaired = repair.get("structured_response")
                if repaired is None:
                    structured = None
                else:
                    final = AgentAnswer.model_validate(repaired)
                    structured = final
                    support_status = final.support_status
                    answer, valid_citations, invalid = await self._check_answer(
                        reader=reader,
                        run_state=run_state,
                        cited=cited,
                        task_name=task_name,
                        answer=final.answer,
                        declared=final.citations,
                        messages=messages_out,
                    )
        status = "answered"
        if run_state.recording_failed:
            status = "recording_failed"
        elif run_state.budget_exhausted:
            status = "budget_exhausted"
        elif run_state.retrieval_failed:
            status = "partial_retrieval"
        elif invalid or structured is None:
            status = "partial"
        elif support_status == "insufficient_evidence":
            status = "insufficient_evidence"
        elif support_status == "supported":
            status = "answered"
        task: AgentTaskRef | None = None
        if task_name is not None:
            current_task = await self._history.get_task(task_name)
            last_sequence = (
                current_task.view.last_event_sequence if current_task.view else 0
            )
            task = {"name": task_name, "last_event_sequence": last_sequence}
        answer, sources = render_citations(
            answer,
            valid_citations,
            [*run_state.fetches.values(), *cited.values()],
        )
        return AgentRunResult(
            answer=answer,
            status=status,
            citations=sources,
            invalid_citations=invalid,
            task=task,
            recording_failures=run_state.recording_failures,
            decisions_read=list(run_state.decisions_read),
            messages=messages_out,
        )

    async def _check_answer(
        self,
        *,
        reader: EvidenceReader,
        run_state: RunState,
        cited: dict[str, FetchOutcome],
        task_name: str | None,
        answer: str,
        declared: list[str],
        messages: list[BaseMessage],
    ) -> tuple[str, list[str], list[str]]:
        """Resolve the citations of an answer, read its sources, and check them.

        An S or P handle that stands in a tool reply of the run is replaced by its
        ev1 id. The
        original text of that id, and of an ev1 id that a reply showed, is read with
        the run's document scope. The text goes into ``cited``, not into the fetches
        that decisions and steps may cite. Any other ev1 id is valid only when the
        run opened its text.

        Args:
            reader: The reader of the run, whose view gives the handles.
            run_state: The run that receives the read documents.
            cited: The text read for citations, by evidence id. Updated in place.
            task_name: The task that records the read sources, or None.
            answer: The answer text.
            declared: The citation ids that the answer declares.
            messages: The messages of the run so far, with its tool replies.

        Returns:
            The answer with its handles replaced, the valid evidence ids, and the
            invalid citations.
        """
        from_handles: list[str] = []
        # The structured answer comes back as a tool message that repeats its handles.
        replies = "\n".join(
            str(message.content)
            for message in messages
            if isinstance(message, ToolMessage) and message.name != AgentAnswer.__name__
        )

        def evidence_id_of(token: str) -> str | None:
            evidence_id = reader.evidence_id_of(token)
            if evidence_id is None or not re.search(rf"\b{token}\b", replies):
                return None
            from_handles.append(evidence_id)
            return evidence_id

        answer = resolve_citation_handles(answer, evidence_id_of)
        declared = [evidence_id_of(item) or item for item in declared]
        citations, malformed = _answer_citations(answer, declared)
        if not citations and not malformed:
            return answer, [], []
        to_read = [
            evidence_id
            for evidence_id in dict.fromkeys(
                [*from_handles, *(i for i in citations if i in run_state.shown_ids)]
            )
            if evidence_id not in run_state.fetches and evidence_id not in cited
        ]
        if to_read:
            result = await fetch_evidence(
                self._graph_store,
                to_read,
                scope=self._scope,
                timeout=self._settings.request_deadline_seconds,
            )
            read_ids: list[str] = []
            for outcome in result.outcomes:
                if outcome.status in (FetchStatus.FAILED, FetchStatus.PARTIAL):
                    run_state.retrieval_failed = True
                if outcome.status is not FetchStatus.OK:
                    continue
                cited[outcome.evidence_id] = outcome
                read_ids.append(outcome.evidence_id)
                if outcome.document_key is not None:
                    run_state.read_document_keys.add(outcome.document_key)
            if task_name is not None and read_ids:
                await record_event_or_flag(
                    self._history,
                    task_name,
                    run_state,
                    EventKind.NOTE,
                    tool_name="fetched_evidence",
                    payload=json.dumps(read_ids),
                )
        citation_result = await check_citations(
            self._graph_store,
            citations,
            [*run_state.fetches, *cited],
            scope=self._scope,
        )
        valid = [
            check.evidence_id
            for check in citation_result.checks
            if check.verdict.value == "valid"
        ]
        invalid = [
            check.evidence_id
            for check in citation_result.checks
            if check.verdict.value != "valid"
        ]
        return answer, valid, invalid + malformed


async def _mark_interrupted_steps(
    history: ConversationHistory, task_name: str, run_state: RunState
) -> None:
    """Mark every step a stopped run left in progress as unknown.

    The earlier run ended before it recorded their outcome. Unknown steps are
    rerun by the next run, and the view shows that they were not completed.
    """
    after_name = None
    while True:
        page = await history.list_steps(
            task_name,
            StepState.IN_PROGRESS,
            after_name=after_name,
            limit=50,
        )
        for step in page.steps:
            try:
                outcome = await history.set_step(
                    task_name, step.name, StepState.UNKNOWN, kind=step.kind
                )
            except Exception as exc:  # noqa: BLE001
                run_state.fail_recording(f"set_step {step.name}: {exc!r}")
                continue
            if not outcome.recorded:
                run_state.fail_recording(f"set_step {step.name}: {outcome.error}")
        if not page.truncated or page.next_after_name is None:
            return
        after_name = page.next_after_name


async def _completed_results(
    history: ConversationHistory,
    task_name: str,
    *,
    max_chars: int,
) -> str:
    """Render the stored result of each completed step, up to a character bound."""
    lines: list[str] = []
    used = 0
    after_name = None
    while True:
        page = await history.list_steps(
            task_name, StepState.COMPLETED, after_name=after_name, limit=50
        )
        for step in page.steps:
            if step.result_validity.value != "reusable":
                refs = [
                    f"{_support_reference(support)}"
                    f"{' (historical)' if not support.current else ''}"
                    for support in step.result_supports
                ]
                line = f"- {step.name}: (not reusable; review current supports {refs})"
                cost = len(line) + bool(lines)
                if used + cost > max_chars:
                    return ("\n".join(lines + ["(more completed steps omitted)"]))[
                        :max_chars
                    ]
                lines.append(line)
                used += cost
                continue
            if step.result_event_sequence is None:
                text = "(no stored result)"
            else:
                lookup = await history.fetch_event(
                    task_name, step.result_event_sequence
                )
                event = lookup.event if lookup.found else None
                text = event.payload if event is not None else "(stored result missing)"
                if event is not None and event.redacted_at:
                    text = "(stored result redacted; unavailable)"
                elif event is not None and event.truncated:
                    text = f"(truncated stored result) {text}"
            line = f"- {step.name}: {text}"
            room = max_chars - used - bool(lines)
            if room <= 0:
                return ("\n".join(lines + ["(more completed steps omitted)"]))[
                    :max_chars
                ]
            if len(line) > room:
                marker = " (truncated for context)"
                line = f"{line[: max(0, room - len(marker))]}{marker}"[:room]
            used += len(line) + bool(lines)
            lines.append(line)
        if not page.truncated or page.next_after_name is None:
            return "\n".join(lines)
        after_name = page.next_after_name


def _support_reference(
    support: DocumentSupport | EventSupport | DecisionSupport,
) -> str:
    """Render only the stable identity of a current step support."""
    if isinstance(support, DocumentSupport):
        return support.evidence_id
    if isinstance(support, EventSupport):
        return f"{support.task_name} event {support.sequence}"
    return f"decision {support.decision_id}"


def _repair_request(invalid: list[str]) -> str:
    """Name the citations that failed the check, for the repair turn."""
    return (
        "Repair once. Remove each citation that is not a source id from the replies, "
        "such as an E, R, C or D id. Cite a source by its S or P id, or by an ev1: id "
        f"that a reply shows. Invalid ids: {invalid}"
    )


def _answer_citations(answer: str, declared: list[str]) -> tuple[list[str], list[str]]:
    """Parse citation syntax from the answer and its declared citation fields."""
    text = "\n".join([answer, *(f"[{item}]" for item in declared)])
    parsed = parse_citations(text)
    return list(dict.fromkeys(parsed.ids)), list(parsed.malformed_tokens)
