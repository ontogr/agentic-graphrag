---
title: agrag.common.data_models.extraction_reply.ReplyEntity
sidebar_label: ReplyEntity
---

# `agrag.common.data_models.extraction_reply.ReplyEntity` \{#agrag-common-data_models-extraction_reply-ReplyEntity}

Bases: <code>BaseModel</code>

One entity a model reported, with the text it found.

**Attributes:**

- [**label**](#agrag-common-data_models-extraction_reply-ReplyEntity-label) (<code>str</code>) – The entity type the model chose, or "" when it gave none.
- [**text**](#agrag-common-data_models-extraction_reply-ReplyEntity-text) (<code>str</code>) – The surface form the model reported, or "" when it gave none.
- [**description**](#agrag-common-data_models-extraction_reply-ReplyEntity-description) (<code>str</code>) – One sentence about the entity, or "" when the model gave
  none.
- [**properties**](#agrag-common-data_models-extraction_reply-ReplyEntity-properties) (<code>dict\[str, object\]</code>) – Property values keyed by name, when the model supplies them.
- [**is_source_document**](#agrag-common-data_models-extraction_reply-ReplyEntity-is_source_document) (<code>bool</code>) – Whether the entity names the passage's own document.

## `description` \{#agrag-common-data_models-extraction_reply-ReplyEntity-description}

```python
description: str = ''
```

## `is_source_document` \{#agrag-common-data_models-extraction_reply-ReplyEntity-is_source_document}

```python
is_source_document: bool = False
```

## `label` \{#agrag-common-data_models-extraction_reply-ReplyEntity-label}

```python
label: str = ''
```

## `properties` \{#agrag-common-data_models-extraction_reply-ReplyEntity-properties}

```python
properties: dict[str, object] = Field(default_factory=dict)
```

## `text` \{#agrag-common-data_models-extraction_reply-ReplyEntity-text}

```python
text: str = ''
```
