---
title: agrag.common.data_models.task.Event
sidebar_label: Event
---

# `agrag.common.data_models.task.Event` \{#agrag-common-data_models-task-Event}

Bases: <code>BaseModel</code>

One raw event appended to a task.

**Attributes:**

- [**id**](#agrag-common-data_models-task-Event-id) (<code>UUID</code>) – Identifier derived from the task id and the sequence number.
- [**task_id**](#agrag-common-data_models-task-Event-task_id) (<code>UUID</code>) – The task the event belongs to.
- [**sequence**](#agrag-common-data_models-task-Event-sequence) (<code>int</code>) – Gapless position of the event in its task, starting at 1.
- [**kind**](#agrag-common-data_models-task-Event-kind) (<code>[EventKind](EventKind.md)</code>) – Kind of event.
- [**role**](#agrag-common-data_models-task-Event-role) (<code>str | None</code>) – Speaker role for a message, or None.
- [**tool_name**](#agrag-common-data_models-task-Event-tool_name) (<code>str | None</code>) – Tool or source name for a tool event, or None.
- [**payload**](#agrag-common-data_models-task-Event-payload) (<code>str</code>) – Stored event text. Cut to the payload limit when
  `truncated` is true, and replaced with the redaction marker
  after redaction.
- [**payload_sha256**](#agrag-common-data_models-task-Event-payload_sha256) (<code>str</code>) – SHA-256 of the full text, before any cut.
- [**truncated**](#agrag-common-data_models-task-Event-truncated) (<code>bool</code>) – Whether the stored payload is shorter than the full text.
- [**author**](#agrag-common-data_models-task-Event-author) (<code>str</code>) – The agent that recorded the event.
- [**recorded_at**](#agrag-common-data_models-task-Event-recorded_at) (<code>datetime</code>) – When the event was recorded.
- [**redacted_at**](#agrag-common-data_models-task-Event-redacted_at) (<code>datetime | None</code>) – When the payload was redacted, or None while available.

## `author` \{#agrag-common-data_models-task-Event-author}

```python
author: str
```

## `id` \{#agrag-common-data_models-task-Event-id}

```python
id: UUID
```

## `kind` \{#agrag-common-data_models-task-Event-kind}

```python
kind: EventKind
```

## `model_config` \{#agrag-common-data_models-task-Event-model_config}

```python
model_config = ConfigDict(frozen=True)
```

## `payload` \{#agrag-common-data_models-task-Event-payload}

```python
payload: str
```

## `payload_sha256` \{#agrag-common-data_models-task-Event-payload_sha256}

```python
payload_sha256: str
```

## `recorded_at` \{#agrag-common-data_models-task-Event-recorded_at}

```python
recorded_at: datetime
```

## `redacted_at` \{#agrag-common-data_models-task-Event-redacted_at}

```python
redacted_at: datetime | None = None
```

## `role` \{#agrag-common-data_models-task-Event-role}

```python
role: str | None
```

## `sequence` \{#agrag-common-data_models-task-Event-sequence}

```python
sequence: int
```

## `task_id` \{#agrag-common-data_models-task-Event-task_id}

```python
task_id: UUID
```

## `tool_name` \{#agrag-common-data_models-task-Event-tool_name}

```python
tool_name: str | None
```

## `truncated` \{#agrag-common-data_models-task-Event-truncated}

```python
truncated: bool
```
