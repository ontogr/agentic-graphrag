---
title: agrag.common.data_models.document.DocumentSummary
sidebar_label: DocumentSummary
---

# `agrag.common.data_models.document.DocumentSummary` \{#agrag-common-data_models-document-DocumentSummary}

Bases: <code>BaseModel</code>

Identity and current version of one stored document.

**Attributes:**

- [**document_key**](#agrag-common-data_models-document-DocumentSummary-document_key) (<code>str</code>) – The stable key of the document.
- [**activation_sequence**](#agrag-common-data_models-document-DocumentSummary-activation_sequence) (<code>int</code>) – The number of versions activated for the key.
- [**content_hash**](#agrag-common-data_models-document-DocumentSummary-content_hash) (<code>str | None</code>) – The content hash of the current version, or None.
- [**run**](#agrag-common-data_models-document-DocumentSummary-run) (<code>[DocumentRunStatus](../document_run/DocumentRunStatus.md) | None</code>) – The run that saves the document, or None when it has none. A
  complete run keeps its chunk counts. Its saved chunks are searchable.

## `activation_sequence` \{#agrag-common-data_models-document-DocumentSummary-activation_sequence}

```python
activation_sequence: int = 0
```

## `content_hash` \{#agrag-common-data_models-document-DocumentSummary-content_hash}

```python
content_hash: str | None = None
```

## `document_key` \{#agrag-common-data_models-document-DocumentSummary-document_key}

```python
document_key: str
```

## `incomplete` \{#agrag-common-data_models-document-DocumentSummary-incomplete}

```python
incomplete: bool
```

Return whether the document still has chunks to save or has stopped.

## `model_config` \{#agrag-common-data_models-document-DocumentSummary-model_config}

```python
model_config = ConfigDict(frozen=True)
```

## `run` \{#agrag-common-data_models-document-DocumentSummary-run}

```python
run: DocumentRunStatus | None = None
```
