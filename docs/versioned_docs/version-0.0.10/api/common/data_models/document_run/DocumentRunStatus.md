---
title: agrag.common.data_models.document_run.DocumentRunStatus
sidebar_label: DocumentRunStatus
---

# `agrag.common.data_models.document_run.DocumentRunStatus` \{#agrag-common-data_models-document_run-DocumentRunStatus}

Bases: <code>BaseModel</code>

Progress of the run that saves one document, and the next call that moves it on.

**Attributes:**

- [**document_key**](#agrag-common-data_models-document_run-DocumentRunStatus-document_key) (<code>str</code>) – The key of the document the run saves.
- [**state**](#agrag-common-data_models-document_run-DocumentRunStatus-state) (<code>[DocumentRunState](DocumentRunState.md)</code>) – The lifecycle state of the run.
- [**chunks_total**](#agrag-common-data_models-document_run-DocumentRunStatus-chunks_total) (<code>int</code>) – How many chunks the run saves in total.
- [**chunks_done**](#agrag-common-data_models-document_run-DocumentRunStatus-chunks_done) (<code>int</code>) – How many chunks are saved.
- [**chunks_left**](#agrag-common-data_models-document_run-DocumentRunStatus-chunks_left) (<code>int</code>) – How many chunks are not saved yet and have not failed.
- [**chunks_failed**](#agrag-common-data_models-document_run-DocumentRunStatus-chunks_failed) (<code>int</code>) – How many chunks failed on every attempt.
- [**cause**](#agrag-common-data_models-document_run-DocumentRunStatus-cause) (<code>str | None</code>) – The error message of the failure that stopped the run, or None.
- [**waiting**](#agrag-common-data_models-document_run-DocumentRunStatus-waiting) (<code>str | None</code>) – Why the run's last attempt could not proceed, or None.
- [**next_call**](#agrag-common-data_models-document_run-DocumentRunStatus-next_call) (<code>str | None</code>) – The call that moves the run on, or None when it is complete.

## `cause` \{#agrag-common-data_models-document_run-DocumentRunStatus-cause}

```python
cause: str | None = None
```

## `chunks_done` \{#agrag-common-data_models-document_run-DocumentRunStatus-chunks_done}

```python
chunks_done: int
```

## `chunks_failed` \{#agrag-common-data_models-document_run-DocumentRunStatus-chunks_failed}

```python
chunks_failed: int
```

## `chunks_left` \{#agrag-common-data_models-document_run-DocumentRunStatus-chunks_left}

```python
chunks_left: int
```

## `chunks_total` \{#agrag-common-data_models-document_run-DocumentRunStatus-chunks_total}

```python
chunks_total: int
```

## `document_key` \{#agrag-common-data_models-document_run-DocumentRunStatus-document_key}

```python
document_key: str
```

## `is_unfinished` \{#agrag-common-data_models-document_run-DocumentRunStatus-is_unfinished}

```python
is_unfinished: bool
```

Return whether the run has chunks left to save or needs a decision.

## `model_config` \{#agrag-common-data_models-document_run-DocumentRunStatus-model_config}

```python
model_config = ConfigDict(frozen=True)
```

## `next_call` \{#agrag-common-data_models-document_run-DocumentRunStatus-next_call}

```python
next_call: str | None = None
```

## `state` \{#agrag-common-data_models-document_run-DocumentRunStatus-state}

```python
state: DocumentRunState
```

## `waiting` \{#agrag-common-data_models-document_run-DocumentRunStatus-waiting}

```python
waiting: str | None = None
```
