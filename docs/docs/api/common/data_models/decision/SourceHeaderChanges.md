---
title: agrag.common.data_models.decision.SourceHeaderChanges
sidebar_label: SourceHeaderChanges
---

# `agrag.common.data_models.decision.SourceHeaderChanges` \{#agrag-common-data_models-decision-SourceHeaderChanges}

Bases: <code>BaseModel</code>

The header values that changed in the last metadata-only re-ingest.

**Attributes:**

- [**document_key**](#agrag-common-data_models-decision-SourceHeaderChanges-document_key) (<code>str</code>) – The stable key of the re-ingested document.
- [**changes**](#agrag-common-data_models-decision-SourceHeaderChanges-changes) (<code>dict\[str, [HeaderChange](HeaderChange.md)\]</code>) – The changed header keys, which are `title`, `published_at`,
  `content_date` and the metadata keys, mapped to their values.

## `changes` \{#agrag-common-data_models-decision-SourceHeaderChanges-changes}

```python
changes: dict[str, HeaderChange]
```

## `document_key` \{#agrag-common-data_models-decision-SourceHeaderChanges-document_key}

```python
document_key: str
```

## `model_config` \{#agrag-common-data_models-decision-SourceHeaderChanges-model_config}

```python
model_config = ConfigDict(frozen=True)
```
