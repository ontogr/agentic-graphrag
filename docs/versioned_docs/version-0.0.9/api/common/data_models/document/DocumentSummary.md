---
title: agrag.common.data_models.document.DocumentSummary
sidebar_label: DocumentSummary
---

# `agrag.common.data_models.document.DocumentSummary` \{#agrag-common-data_models-document-DocumentSummary}

Bases: <code>BaseModel</code>

Identity and current version of one stored document.

**Attributes:**

- [**activation_seq**](#agrag-common-data_models-document-DocumentSummary-activation_seq) (<code>int</code>) –
- [**content_hash**](#agrag-common-data_models-document-DocumentSummary-content_hash) (<code>str | None</code>) –
- [**document_key**](#agrag-common-data_models-document-DocumentSummary-document_key) (<code>str</code>) –
- [**model_config**](#agrag-common-data_models-document-DocumentSummary-model_config) –

## `activation_seq` \{#agrag-common-data_models-document-DocumentSummary-activation_seq}

```python
activation_seq: int = 0
```

## `content_hash` \{#agrag-common-data_models-document-DocumentSummary-content_hash}

```python
content_hash: str | None = None
```

## `document_key` \{#agrag-common-data_models-document-DocumentSummary-document_key}

```python
document_key: str
```

## `model_config` \{#agrag-common-data_models-document-DocumentSummary-model_config}

```python
model_config = ConfigDict(frozen=True)
```
