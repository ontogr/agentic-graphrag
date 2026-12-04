---
title: agrag.ingestion.errors.DocumentRunInProgressError
sidebar_label: DocumentRunInProgressError
---

# `agrag.ingestion.errors.DocumentRunInProgressError` \{#agrag-ingestion-errors-DocumentRunInProgressError}

```python
DocumentRunInProgressError(status:DocumentRunStatus) -> None
```

Bases: <code>Exception</code>

A write was refused because the key has a run that is not complete.

**Attributes:**

- [**status**](#agrag-ingestion-errors-DocumentRunInProgressError-status) – The status of the unfinished run, including the call that
  moves it on.

## `status` \{#agrag-ingestion-errors-DocumentRunInProgressError-status}

```python
status = status
```
