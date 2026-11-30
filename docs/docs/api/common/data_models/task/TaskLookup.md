---
title: agrag.common.data_models.task.TaskLookup
sidebar_label: TaskLookup
---

# `agrag.common.data_models.task.TaskLookup` \{#agrag-common-data_models-task-TaskLookup}

Bases: <code>BaseModel</code>

The result of reading a task view by name.

**Attributes:**

- [**found**](#agrag-common-data_models-task-TaskLookup-found) (<code>bool</code>) – Whether a task with that name exists in the project.
- [**view**](#agrag-common-data_models-task-TaskLookup-view) (<code>[TaskView](TaskView.md) | None</code>) – The resume view, or None when the task is not found.
- [**task_id**](#agrag-common-data_models-task-TaskLookup-task_id) (<code>str | None</code>) – The stored task id, or None when the task is not found. The id
  is derived from the name, so it is the same for a recreated task.
- [**created_at**](#agrag-common-data_models-task-TaskLookup-created_at) (<code>datetime | None</code>) – When the stored task was created, or None when the task is
  not found. Together with `task_id` it identifies the task a
  deletion approval applies to.

## `created_at` \{#agrag-common-data_models-task-TaskLookup-created_at}

```python
created_at: datetime | None = None
```

## `found` \{#agrag-common-data_models-task-TaskLookup-found}

```python
found: bool
```

## `model_config` \{#agrag-common-data_models-task-TaskLookup-model_config}

```python
model_config = ConfigDict(frozen=True)
```

## `task_id` \{#agrag-common-data_models-task-TaskLookup-task_id}

```python
task_id: str | None = None
```

## `view` \{#agrag-common-data_models-task-TaskLookup-view}

```python
view: TaskView | None = None
```
