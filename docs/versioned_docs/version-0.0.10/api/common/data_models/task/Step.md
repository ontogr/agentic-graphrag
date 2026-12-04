---
title: agrag.common.data_models.task.Step
sidebar_label: Step
---

# `agrag.common.data_models.task.Step` \{#agrag-common-data_models-task-Step}

Bases: <code>BaseModel</code>

A named step of a task with an explicit state.

**Attributes:**

- [**id**](#agrag-common-data_models-task-Step-id) (<code>UUID</code>) – Identifier derived from the task id and the step name.
- [**task_id**](#agrag-common-data_models-task-Step-task_id) (<code>UUID</code>) – The task the step belongs to.
- [**name**](#agrag-common-data_models-task-Step-name) (<code>str</code>) – Step name, unique within the task.
- [**kind**](#agrag-common-data_models-task-Step-kind) (<code>[StepKind](StepKind.md)</code>) – Broad category of the step.
- [**state**](#agrag-common-data_models-task-Step-state) (<code>[StepState](StepState.md)</code>) – Current state.
- [**result_event_sequence**](#agrag-common-data_models-task-Step-result_event_sequence) (<code>int | None</code>) – Sequence number of the event that holds the
  step's result, or None.
- [**updated_sequence**](#agrag-common-data_models-task-Step-updated_sequence) (<code>int</code>) – The task's event sequence number when the step was
  last set.

## `id` \{#agrag-common-data_models-task-Step-id}

```python
id: UUID
```

## `kind` \{#agrag-common-data_models-task-Step-kind}

```python
kind: StepKind
```

## `model_config` \{#agrag-common-data_models-task-Step-model_config}

```python
model_config = ConfigDict(frozen=True)
```

## `name` \{#agrag-common-data_models-task-Step-name}

```python
name: str
```

## `result_basis` \{#agrag-common-data_models-task-Step-result_basis}

```python
result_basis: StepResultBasis = StepResultBasis.UNKNOWN
```

## `result_event_sequence` \{#agrag-common-data_models-task-Step-result_event_sequence}

```python
result_event_sequence: int | None
```

## `result_supports` \{#agrag-common-data_models-task-Step-result_supports}

```python
result_supports: list[Support] = Field(default_factory=list)
```

## `state` \{#agrag-common-data_models-task-Step-state}

```python
state: StepState
```

## `task_id` \{#agrag-common-data_models-task-Step-task_id}

```python
task_id: UUID
```

## `updated_sequence` \{#agrag-common-data_models-task-Step-updated_sequence}

```python
updated_sequence: int
```
