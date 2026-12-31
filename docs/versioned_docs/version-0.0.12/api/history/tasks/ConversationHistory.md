---
title: agrag.history.tasks.ConversationHistory
sidebar_label: ConversationHistory
---

# `agrag.history.tasks.ConversationHistory` \{#agrag-history-tasks-ConversationHistory}

```python
ConversationHistory(store:GraphStore, *, project_id:str, agent_id:str, scope:frozenset[str] | None = None) -> None
```

Durable task state for one project, written on behalf of one agent.

Operations take the project and author from this constructor. Each write
takes an optional `request_id`. A repeated write with the same id and
arguments returns the stored result, and the same id with other arguments
returns `request_id_reused`.

**Functions:**

- [**create_task**](#agrag-history-tasks-ConversationHistory-create_task) – Create a task, or return the existing task of that name.
- [**fetch_event**](#agrag-history-tasks-ConversationHistory-fetch_event) – Read one exact event and its redaction state from this project.
- [**get_task**](#agrag-history-tasks-ConversationHistory-get_task) – Read the bounded resume view of a task.
- [**list_events**](#agrag-history-tasks-ConversationHistory-list_events) – Read events of a task in sequence order, one page at a time.
- [**list_steps**](#agrag-history-tasks-ConversationHistory-list_steps) – Read one bounded page of steps, with a name cursor for continuation.
- [**read_source_documents**](#agrag-history-tasks-ConversationHistory-read_source_documents) – Read the documents behind history content that is about to be delivered.
- [**record_decision_reads**](#agrag-history-tasks-ConversationHistory-record_decision_reads) – Persist decision ids delivered to a task without writing an event.
- [**record_document_reads**](#agrag-history-tasks-ConversationHistory-record_document_reads) – Persist document keys delivered to a task without writing an event.
- [**record_event**](#agrag-history-tasks-ConversationHistory-record_event) – Append one raw event to a task.
- [**record_source_reads**](#agrag-history-tasks-ConversationHistory-record_source_reads) – Persist the documents behind history content delivered to a task.
- [**set_step**](#agrag-history-tasks-ConversationHistory-set_step) – Create or update a step of a task.

**Parameters:**

- **store** (<code>[GraphStore](../../graphdb/base/GraphStore.md)</code>) – The graph store that holds conversation history.
- **project_id** (<code>str</code>) – The project every operation is scoped to. Use a value
  from trusted configuration.
- **agent_id** (<code>str</code>) – The author recorded on tasks and events.
- **scope** (<code>frozenset\[str\] | None</code>) – Document scope for reads and writes. None allows every
  task, which keeps direct Python callers working.

## `create_task` \{#agrag-history-tasks-ConversationHistory-create_task}

```python
create_task(task_name:str, goal:str, *, request_id:str | None = None, read_document_keys:Sequence[str] = (), read_decision_ids:Sequence[str] = (), read_task_names:Sequence[str] = (), read_documents_unknown:bool = False) -> CreateTaskResult
```

Create a task, or return the existing task of that name.

The reads are kept only when the task is created. An existing task keeps
the reads it has.

**Parameters:**

- **task_name** (<code>str</code>) – The task name, unique within the project.
- **goal** (<code>str</code>) – The goal. An existing task of the same name must have the
  same goal.
- **request_id** (<code>str | None</code>) – Optional id of at most 64 characters for a safe retry.
- **read_document_keys** (<code>Sequence\[str\]</code>) – Keys of the documents the caller read before the
  task existed. They are stored with the new task.
- **read_decision_ids** (<code>Sequence\[str\]</code>) – Ids of the decisions the caller read before the
  task existed. They are stored with the new task.
- **read_task_names** (<code>Sequence\[str\]</code>) – Names of the tasks the caller read before the task
  existed. The documents behind them are stored with the new task.
- **read_documents_unknown** (<code>bool</code>) – Whether the caller read content whose
  documents are not known. The new task then has no document list.

**Returns:**

- <code>[CreateTaskResult](../../common/data_models/task/CreateTaskResult.md)</code> – The task when recorded. Otherwise `task_exists` when the name is
- <code>[CreateTaskResult](../../common/data_models/task/CreateTaskResult.md)</code> – taken by a task with another goal.

## `fetch_event` \{#agrag-history-tasks-ConversationHistory-fetch_event}

```python
fetch_event(task_name:str, sequence:int) -> EventLookup
```

Read one exact event and its redaction state from this project.

## `get_task` \{#agrag-history-tasks-ConversationHistory-get_task}

```python
get_task(task_name:str) -> TaskLookup
```

Read the bounded resume view of a task.

The view has the goal, state, last event sequence number and the first
steps in view order, with counts for every state. It has no event
bodies.

**Parameters:**

- **task_name** (<code>str</code>) – The task name.

**Returns:**

- <code>[TaskLookup](../../common/data_models/task/TaskLookup.md)</code> – The view when the task exists in this project and is visible under
- <code>[TaskLookup](../../common/data_models/task/TaskLookup.md)</code> – the scope when the view is read. Otherwise `found` is false.

## `list_events` \{#agrag-history-tasks-ConversationHistory-list_events}

```python
list_events(task_name:str, *, after_sequence:int | None = None, limit:int = 50) -> EventPage
```

Read events of a task in sequence order, one page at a time.

**Parameters:**

- **task_name** (<code>str</code>) – The task name.
- **after_sequence** (<code>int | None</code>) – Return events with a larger sequence number than this,
  or the first page when None.
- **limit** (<code>int</code>) – Maximum events in the page, between 1 and 200.

**Returns:**

- <code>[EventPage](../../common/data_models/task/EventPage.md)</code> – The page. When the task is absent or hidden by the scope, `found`
- <code>[EventPage](../../common/data_models/task/EventPage.md)</code> – is false and the page is empty.

## `list_steps` \{#agrag-history-tasks-ConversationHistory-list_steps}

```python
list_steps(task_name:str, state:StepState, *, after_name:str | None = None, limit:int = 50) -> StepPage
```

Read one bounded page of steps, with a name cursor for continuation.

## `read_source_documents` \{#agrag-history-tasks-ConversationHistory-read_source_documents}

```python
read_source_documents(*, task_names:Sequence[str] = (), decision_ids:Sequence[str] = ()) -> tuple[set[str] | None, bool]
```

Read the documents behind history content that is about to be delivered.

A caller that records its reads later keeps these documents, so they are
known after a source task is deleted.

**Parameters:**

- **task_names** (<code>Sequence\[str\]</code>) – Names of the tasks whose content is delivered.
- **decision_ids** (<code>Sequence\[str\]</code>) – Ids of the decisions whose content is delivered.

**Returns:**

- <code>set\[str\] | None</code> – The document keys, or None when they are not known, and whether one
- <code>bool</code> – of the named tasks or decisions no longer exists.

## `record_decision_reads` \{#agrag-history-tasks-ConversationHistory-record_decision_reads}

```python
record_decision_reads(task_name:str, decision_ids:Sequence[str]) -> bool
```

Persist decision ids delivered to a task without writing an event.

A task hidden by the scope is not attributed. This keeps reads on
record when the agent run that received them fails later.

**Parameters:**

- **task_name** (<code>str</code>) – The task the decision content contributed to.
- **decision_ids** (<code>Sequence\[str\]</code>) – Ids of the decisions whose content was delivered.

**Returns:**

- <code>bool</code> – True when the ids were recorded. False for a missing or hidden task,
- <code>bool</code> – and for a task created before decision reads were tracked, which
- <code>bool</code> – keeps no id list.

## `record_document_reads` \{#agrag-history-tasks-ConversationHistory-record_document_reads}

```python
record_document_reads(task_name:str, read_document_keys:Sequence[str]) -> bool
```

Persist document keys delivered to a task without writing an event.

This is the attribution seam used by serving layers that tag a read
with a task identity. A task hidden by the scope is not attributed.

**Parameters:**

- **task_name** (<code>str</code>) – The task the read contributed to.
- **read_document_keys** (<code>Sequence\[str\]</code>) – Keys of the documents whose text was delivered.

**Returns:**

- <code>bool</code> – True when the keys were recorded, False for a missing or hidden
- <code>bool</code> – task.

## `record_event` \{#agrag-history-tasks-ConversationHistory-record_event}

```python
record_event(task_name:str, kind:EventKind, *, role:str | None = None, tool_name:str | None = None, payload:str, read_document_keys:Sequence[str] = (), request_id:str | None = None) -> RecordEventResult
```

Append one raw event to a task.

The payload is cut to `MAX_PAYLOAD_CHARACTERS` when longer, and the
event records the hash of the full text. No model is called.

**Parameters:**

- **task_name** (<code>str</code>) – The task the event belongs to.
- **kind** (<code>[EventKind](../../common/data_models/task/EventKind.md)</code>) – The kind of event.
- **role** (<code>str | None</code>) – The speaker role for a message, or None.
- **tool_name** (<code>str | None</code>) – The tool or source name for a tool event, or None.
- **payload** (<code>str</code>) – The event text.
- **read_document_keys** (<code>Sequence\[str\]</code>) – Document keys the caller read to produce this
  event. They are persisted on the task for scope checks.
- **request_id** (<code>str | None</code>) – Optional id of at most 64 characters for a safe retry.

**Returns:**

- <code>[RecordEventResult](../../common/data_models/task/RecordEventResult.md)</code> – The event when recorded. Otherwise `task_not_found`.

## `record_source_reads` \{#agrag-history-tasks-ConversationHistory-record_source_reads}

```python
record_source_reads(task_name:str, supports:Sequence[SupportInput], *, read_task_names:Sequence[str] = (), read_documents_unknown:bool = False) -> bool
```

Persist the documents behind history content delivered to a task.

The task inherits the documents that the source events, decisions and
tasks rest on, so copied text stays within their scope. A source without
a document list makes this task's list unknown.

**Parameters:**

- **task_name** (<code>str</code>) – The task that received the content.
- **supports** (<code>Sequence\[[SupportInput](../../common/data_models/decision/SupportInput.md)\]</code>) – The events or decisions whose content was delivered.
- **read_task_names** (<code>Sequence\[str\]</code>) – Names of the tasks whose content was delivered.
- **read_documents_unknown** (<code>bool</code>) – Whether content was delivered whose documents
  are not known. The task's list then becomes unknown.

**Returns:**

- <code>bool</code> – True when the documents were recorded. False for a missing or hidden
- <code>bool</code> – task, and when a source no longer exists, so its content must not be
- <code>bool</code> – delivered.

## `set_step` \{#agrag-history-tasks-ConversationHistory-set_step}

```python
set_step(task_name:str, name:str, state:StepState, *, kind:StepKind = StepKind.OTHER, result_event_sequence:int | None = None, result_basis:StepResultBasis = StepResultBasis.UNKNOWN, supports:Sequence[SupportInput] = (), fetched_evidence:Sequence[FetchOutcome] = (), request_id:str | None = None) -> SetStepResult
```

Create or update a step of a task.

**Parameters:**

- **task_name** (<code>str</code>) – The task the step belongs to.
- **name** (<code>str</code>) – The step name, unique within the task.
- **state** (<code>[StepState](../../common/data_models/task/StepState.md)</code>) – The new state. Use `unknown` when the outcome is not known.
- **kind** (<code>[StepKind](../../common/data_models/task/StepKind.md)</code>) – The broad category of the step.
- **result_event_sequence** (<code>int | None</code>) – The sequence number of the event that holds
  the result, or None.
- **result_basis** (<code>[StepResultBasis](../../common/data_models/task/StepResultBasis.md)</code>) – Whether the result is independent, supported, or
  unknown. Supported results are reusable only while available.
- **supports** (<code>Sequence\[[SupportInput](../../common/data_models/decision/SupportInput.md)\]</code>) – Explicit source references for a supported result.
- **fetched_evidence** (<code>Sequence\[[FetchOutcome](../../common/data_models/evidence/FetchOutcome.md)\]</code>) – Current fetch outcomes for document references.
- **request_id** (<code>str | None</code>) – Optional id of at most 64 characters for a safe retry.

**Returns:**

- <code>[SetStepResult](../../common/data_models/task/SetStepResult.md)</code> – The step when recorded. A completed step without a result event
- <code>[SetStepResult](../../common/data_models/task/SetStepResult.md)</code> – gives `result_required`. Otherwise `task_not_found` or
- <code>[SetStepResult](../../common/data_models/task/SetStepResult.md)</code> – `event_not_found` when `result_event_sequence` names no event.
