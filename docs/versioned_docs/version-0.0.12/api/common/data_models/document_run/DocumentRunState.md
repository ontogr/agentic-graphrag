---
title: agrag.common.data_models.document_run.DocumentRunState
sidebar_label: DocumentRunState
---

# `agrag.common.data_models.document_run.DocumentRunState` \{#agrag-common-data_models-document_run-DocumentRunState}

Bases: <code>StrEnum</code>

Lifecycle state of the run that saves one document.

**Attributes:**

- [**RUNNING**](#agrag-common-data_models-document_run-DocumentRunState-RUNNING) – The run still saves chunks, and the open-time resume continues it.
- [**PAUSED**](#agrag-common-data_models-document_run-DocumentRunState-PAUSED) – The run was cancelled. Saved chunks stay, and only an explicit
  resume continues it.
- [**FAILED**](#agrag-common-data_models-document_run-DocumentRunState-FAILED) – A chunk failed on every attempt. The cause is on the status.
- [**COMPLETE**](#agrag-common-data_models-document_run-DocumentRunState-COMPLETE) – Every chunk is saved.

## `COMPLETE` \{#agrag-common-data_models-document_run-DocumentRunState-COMPLETE}

```python
COMPLETE = 'complete'
```

## `FAILED` \{#agrag-common-data_models-document_run-DocumentRunState-FAILED}

```python
FAILED = 'failed'
```

## `PAUSED` \{#agrag-common-data_models-document_run-DocumentRunState-PAUSED}

```python
PAUSED = 'paused'
```

## `RUNNING` \{#agrag-common-data_models-document_run-DocumentRunState-RUNNING}

```python
RUNNING = 'running'
```
