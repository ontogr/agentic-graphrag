"""Middleware for composing configured chat models and capturing task events."""

import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any
from uuid import uuid4

from langchain.agents.middleware.types import (
    AgentMiddleware,
    ModelRequest,
    ModelResponse,
)
from langchain_core.messages import HumanMessage, ToolMessage
from langgraph.errors import GraphBubbleUp

from agrag.common.data_models.evidence import FetchOutcome
from agrag.common.data_models.task import EventKind, StepKind, StepState


_BUDGET_SPENT_NOTE = (
    "The tool budget is spent, so no more evidence tools are available. "
    "Answer now with the answer tool, using only the evidence already gathered."
)


@dataclass
class RunState:
    """Mutable facts accumulated by tools and middleware during one run.

    Attributes:
        max_tool_calls: Tool calls allowed in the run.
        tool_calls: Tool calls admitted so far.
        budget_exhausted: Whether the run reached its tool-call bound.
        recording_failed: Whether an event or decision write did not complete.
        recording_failures: Descriptions of the writes that did not complete.
        retrieval_failed: Whether a read failed, or a reply said a part was not read.
        fetches: Outcomes of the original text delivered whole, by evidence id.
        consulted: Outcomes of all original text delivered, by evidence id and
            activation sequence.
        shown_ids: ev1 ids that a reply showed without the whole text being
            opened. An answer may cite them.
        read_document_keys: Keys of documents whose text this run delivered.
            They are recorded on the task with every event.
        decisions_read: Ids of decisions whose content this run received.
        open_steps: Steps this run set in progress and has not yet resolved,
            by name, with their kind.
    """

    max_tool_calls: int
    tool_calls: int = 0
    budget_exhausted: bool = False
    recording_failed: bool = False
    recording_failures: list[str] = field(default_factory=list)
    retrieval_failed: bool = False
    fetches: dict[str, Any] = field(default_factory=dict)
    consulted: dict[tuple[str, int | None], FetchOutcome] = field(default_factory=dict)
    shown_ids: set[str] = field(default_factory=set)
    read_document_keys: set[str] = field(default_factory=set)
    decisions_read: list[str] = field(default_factory=list)
    open_steps: dict[str, StepKind] = field(default_factory=dict)

    def fail_recording(self, description: str) -> None:
        """Mark that a write did not complete and keep its description."""
        self.recording_failed = True
        self.recording_failures.append(description)


async def record_event_or_flag(
    history: Any,
    task_name: str,
    run_state: RunState,
    kind: EventKind,
    *,
    payload: str,
    role: str | None = None,
    tool_name: str | None = None,
) -> Any:
    """Append one event, retry it once, and flag the run if it still fails.

    The retry reuses one request id, so a write that committed before the
    error returns its stored result instead of a second event.

    Args:
        history: The conversation history that holds the event.
        task_name: The task the event belongs to.
        run_state: The run whose failure flag is set on a lasting error.
        kind: The kind of event.
        payload: The event text.
        role: The speaker role for a message, or None.
        tool_name: The tool or source name for a tool event, or None.

    Returns:
        The stored event, or None when the write did not complete.
    """
    request_id = uuid4().hex
    error = "not recorded"
    for _ in range(2):
        try:
            result = await history.record_event(
                task_name,
                kind,
                role=role,
                tool_name=tool_name,
                payload=payload,
                read_document_keys=sorted(run_state.read_document_keys),
                request_id=request_id,
            )
        except Exception as exc:  # noqa: BLE001 - a store error must end up in the result
            error = repr(exc)
            continue
        if result.recorded:
            return result.event
        error = str(result.error)
    run_state.fail_recording(f"{kind.value} {tool_name or role or ''}: {error}")
    return None


class RoundRobinModelMiddleware(AgentMiddleware):
    """Rotate model requests across configured clients."""

    def __init__(self, models: list[Any]) -> None:
        """Create a rotating model selector."""
        if not models:
            raise ValueError("RoundRobinModelMiddleware needs at least one model.")
        self._models = models
        self._next_index = 0

    def _next_model(self) -> Any:
        """Return the next model in configuration order."""
        model = self._models[self._next_index % len(self._models)]
        self._next_index += 1
        return model

    def wrap_model_call(
        self,
        request: ModelRequest,
        handler: Callable[[ModelRequest], ModelResponse],
    ) -> Any:
        """Invoke the next model in the rotation."""
        return handler(request.override(model=self._next_model()))

    async def awrap_model_call(
        self,
        request: ModelRequest,
        handler: Callable[[ModelRequest], Awaitable[ModelResponse]],
    ) -> Any:
        """Invoke the next model in the rotation asynchronously."""
        return await handler(request.override(model=self._next_model()))


class TaskEventMiddleware(AgentMiddleware):
    """Persist assistant messages, tool calls and tool results as task events.

    A tool that raises does not end the run. Its error is recorded as the tool
    result, the steps this run left in progress are marked failed, and the
    model receives an error tool message so it can react. Without a task, nothing
    is recorded, and the middleware only enforces the tool budget.
    """

    def __init__(
        self, history: Any, task_name: str | None, run_state: RunState
    ) -> None:
        """Bind event capture to one task run, or to no task."""
        self._history = history
        self._task_name = task_name
        self._run_state = run_state

    async def awrap_model_call(
        self,
        request: ModelRequest,
        handler: Callable[[ModelRequest], Awaitable[ModelResponse]],
    ) -> ModelResponse:
        """Record the assistant response before any tool it requests runs.

        Once the tool budget is spent, the model gets no tools except the
        structured answer tool, which the agent binds from its response format.
        """
        # Every tool call is refused after the budget is spent, so a model that
        # still sees tools keeps requesting them until the recursion limit ends
        # the run without an answer.
        if self._run_state.budget_exhausted:
            request = request.override(
                tools=[],
                messages=[*request.messages, HumanMessage(content=_BUDGET_SPENT_NOTE)],
            )
        response = await handler(request)
        for message in response.result:
            await self._record(
                EventKind.MESSAGE,
                role="assistant",
                payload=_message_text(message),
            )
        return response

    async def awrap_tool_call(
        self,
        request: Any,
        handler: Callable[[Any], Awaitable[Any]],
    ) -> Any:
        """Record a tool call, then its result or the error that replaced it."""
        call = request.tool_call
        await self._record(
            EventKind.TOOL_CALL,
            tool_name=call["name"],
            payload=json.dumps(
                {"tool_call_id": call["id"], "arguments": call["args"]}, default=str
            ),
        )
        if self._run_state.tool_calls >= self._run_state.max_tool_calls:
            self._run_state.budget_exhausted = True
            result = ToolMessage(
                content="Tool budget exhausted.",
                tool_call_id=call["id"],
                name=call["name"],
                status="error",
            )
            await self._record_tool_result(call, result.content)
            return result
        self._run_state.tool_calls += 1
        self._run_state.budget_exhausted |= (
            self._run_state.tool_calls >= self._run_state.max_tool_calls
        )
        try:
            result = await handler(request)
        except GraphBubbleUp:
            raise
        except Exception as exc:
            error = f"error: {type(exc).__name__}: {exc}"
            event = await self._record_tool_result(call, error)
            await self._fail_open_steps(event.sequence if event is not None else None)
            return ToolMessage(
                content=error,
                tool_call_id=call["id"],
                name=call["name"],
                status="error",
            )
        event = await self._record_tool_result(call, _tool_result_text(result))
        if event is not None and isinstance(result, ToolMessage):
            reference = json.dumps(
                {"task_name": self._task_name, "sequence": event.sequence}
            )
            result = result.model_copy(
                update={
                    "content": f"{_tool_result_text(result)}\n\n"
                    f"Recorded event support: {reference}"
                }
            )
        return result

    async def _record(
        self,
        kind: EventKind,
        *,
        payload: str,
        role: str | None = None,
        tool_name: str | None = None,
    ) -> Any:
        """Append an event to the task, or do nothing when the run has no task."""
        if self._task_name is None:
            return None
        return await record_event_or_flag(
            self._history,
            self._task_name,
            self._run_state,
            kind,
            payload=payload,
            role=role,
            tool_name=tool_name,
        )

    async def _record_tool_result(self, call: Any, content: Any) -> Any:
        """Store a result with the identifier of its originating tool call."""
        return await self._record(
            EventKind.TOOL_RESULT,
            tool_name=call["name"],
            payload=json.dumps({"tool_call_id": call["id"], "content": content}),
        )

    async def _fail_open_steps(self, result_event_sequence: int | None) -> None:
        """Mark each step this run left in progress as failed."""
        for name, kind in list(self._run_state.open_steps.items()):
            try:
                outcome = await self._history.set_step(
                    self._task_name,
                    name,
                    StepState.FAILED,
                    kind=kind,
                    result_event_sequence=result_event_sequence,
                )
            except Exception as exc:  # noqa: BLE001 - a store error must end up in the result
                self._run_state.fail_recording(f"set_step {name}: {exc!r}")
                continue
            if not outcome.recorded:
                self._run_state.fail_recording(f"set_step {name}: {outcome.error}")
            else:
                self._run_state.open_steps.pop(name, None)


def _message_text(message: Any) -> str:
    """Return a model message's content for the task event."""
    content = getattr(message, "content", "")
    return content if isinstance(content, str) else str(content)


def _tool_result_text(result: Any) -> str:
    """Return a tool's message content, or its text form for other returns."""
    content = getattr(result, "content", None)
    if isinstance(content, str):
        return content
    return str(result)
