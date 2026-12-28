---
title: agrag.common.data_models.expansion.SourceRef
sidebar_label: SourceRef
---

# `agrag.common.data_models.expansion.SourceRef` \{#agrag-common-data_models-expansion-SourceRef}

Bases: <code>BaseModel</code>

Where a passage states a connection.

**Attributes:**

- [**evidence_id**](#agrag-common-data_models-expansion-SourceRef-evidence_id) (<code>str</code>) – The exact span, or the whole passage when no exact place is
  known. Fetch it to read the words.
- [**exact**](#agrag-common-data_models-expansion-SourceRef-exact) (<code>bool</code>) – Whether `evidence_id` is the exact span.
- [**passage_id**](#agrag-common-data_models-expansion-SourceRef-passage_id) (<code>str</code>) – The evidence id of the whole passage.
- [**document_key**](#agrag-common-data_models-expansion-SourceRef-document_key) (<code>str</code>) – The key of the document.
- [**version_id**](#agrag-common-data_models-expansion-SourceRef-version_id) (<code>str | None</code>) – The id of the document version it was read from, when stored.
- [**quote**](#agrag-common-data_models-expansion-SourceRef-quote) (<code>str | None</code>) – The stored words that state a relation, or None.

## `document_key` \{#agrag-common-data_models-expansion-SourceRef-document_key}

```python
document_key: str
```

## `evidence_id` \{#agrag-common-data_models-expansion-SourceRef-evidence_id}

```python
evidence_id: str
```

## `exact` \{#agrag-common-data_models-expansion-SourceRef-exact}

```python
exact: bool
```

## `passage_id` \{#agrag-common-data_models-expansion-SourceRef-passage_id}

```python
passage_id: str
```

## `quote` \{#agrag-common-data_models-expansion-SourceRef-quote}

```python
quote: str | None = None
```

## `version_id` \{#agrag-common-data_models-expansion-SourceRef-version_id}

```python
version_id: str | None = None
```
