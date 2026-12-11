---
title: agrag.common.data_models.decision.DocumentSupportStaleness
sidebar_label: DocumentSupportStaleness
---

# `agrag.common.data_models.decision.DocumentSupportStaleness` \{#agrag-common-data_models-decision-DocumentSupportStaleness}

Bases: <code>BaseModel</code>

The staleness of one document support, computed when a decision is read.

**Attributes:**

- [**status**](#agrag-common-data_models-decision-DocumentSupportStaleness-status) (<code>[SupportStaleness](SupportStaleness.md)</code>) – The staleness status.
- [**label**](#agrag-common-data_models-decision-DocumentSupportStaleness-label) (<code>str | None</code>) – A short note for the status, or None when the status needs none.
- [**old_text**](#agrag-common-data_models-decision-DocumentSupportStaleness-old_text) (<code>str | None</code>) – The cited passage as recorded, cut to the snippet length, or
  None when it is not returned. It is never returned for a removed
  source.
- [**new_text**](#agrag-common-data_models-decision-DocumentSupportStaleness-new_text) (<code>str | None</code>) – The current passage with the same heading path that best
  matches `old_text`, cut to the snippet length, or None when no
  such passage exists.

## `label` \{#agrag-common-data_models-decision-DocumentSupportStaleness-label}

```python
label: str | None = None
```

## `model_config` \{#agrag-common-data_models-decision-DocumentSupportStaleness-model_config}

```python
model_config = ConfigDict(frozen=True)
```

## `new_text` \{#agrag-common-data_models-decision-DocumentSupportStaleness-new_text}

```python
new_text: str | None = None
```

## `old_text` \{#agrag-common-data_models-decision-DocumentSupportStaleness-old_text}

```python
old_text: str | None = None
```

## `status` \{#agrag-common-data_models-decision-DocumentSupportStaleness-status}

```python
status: SupportStaleness
```
