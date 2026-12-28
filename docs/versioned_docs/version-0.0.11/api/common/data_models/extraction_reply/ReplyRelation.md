---
title: agrag.common.data_models.extraction_reply.ReplyRelation
sidebar_label: ReplyRelation
---

# `agrag.common.data_models.extraction_reply.ReplyRelation` \{#agrag-common-data_models-extraction_reply-ReplyRelation}

Bases: <code>BaseModel</code>

One relation whose endpoints are named by their surface text.

**Attributes:**

- [**label**](#agrag-common-data_models-extraction_reply-ReplyRelation-label) (<code>str</code>) – The relation type the model chose, or "" when it gave none.
- [**source_text**](#agrag-common-data_models-extraction_reply-ReplyRelation-source_text) (<code>str</code>) – The source endpoint's surface form, or "" when it gave none.
- [**target_text**](#agrag-common-data_models-extraction_reply-ReplyRelation-target_text) (<code>str</code>) – The target endpoint's surface form, or "" when it gave none.
- [**source_ref**](#agrag-common-data_models-extraction_reply-ReplyRelation-source_ref) (<code>str</code>) – The ref of the source entity, or "" when it gave none.
- [**target_ref**](#agrag-common-data_models-extraction_reply-ReplyRelation-target_ref) (<code>str</code>) – The ref of the target entity, or "" when it gave none.
- [**quote**](#agrag-common-data_models-extraction_reply-ReplyRelation-quote) (<code>str</code>) – The words of the passage that state the relation, or "" when it
  gave none.

## `label` \{#agrag-common-data_models-extraction_reply-ReplyRelation-label}

```python
label: str = ''
```

## `quote` \{#agrag-common-data_models-extraction_reply-ReplyRelation-quote}

```python
quote: str = ''
```

## `source_ref` \{#agrag-common-data_models-extraction_reply-ReplyRelation-source_ref}

```python
source_ref: str = ''
```

## `source_text` \{#agrag-common-data_models-extraction_reply-ReplyRelation-source_text}

```python
source_text: str = ''
```

## `target_ref` \{#agrag-common-data_models-extraction_reply-ReplyRelation-target_ref}

```python
target_ref: str = ''
```

## `target_text` \{#agrag-common-data_models-extraction_reply-ReplyRelation-target_text}

```python
target_text: str = ''
```
