---
title: agrag.common.data_models.extraction_reply.ExtractionReply
sidebar_label: ExtractionReply
---

# `agrag.common.data_models.extraction_reply.ExtractionReply` \{#agrag-common-data_models-extraction_reply-ExtractionReply}

Bases: <code>BaseModel</code>

The full reply to one extraction call.

**Attributes:**

- [**entities**](#agrag-common-data_models-extraction_reply-ExtractionReply-entities) (<code>list\[[ReplyEntity](ReplyEntity.md)\]</code>) – The entities the model reported.
- [**relations**](#agrag-common-data_models-extraction_reply-ExtractionReply-relations) (<code>list\[[ReplyRelation](ReplyRelation.md)\]</code>) – The relations the model reported.
- [**claims**](#agrag-common-data_models-extraction_reply-ExtractionReply-claims) (<code>list\[[ReplyClaim](ReplyClaim.md)\]</code>) – The claims the model reported.

## `claims` \{#agrag-common-data_models-extraction_reply-ExtractionReply-claims}

```python
claims: list[ReplyClaim] = Field(default_factory=list)
```

## `entities` \{#agrag-common-data_models-extraction_reply-ExtractionReply-entities}

```python
entities: list[ReplyEntity] = Field(default_factory=list)
```

## `relations` \{#agrag-common-data_models-extraction_reply-ExtractionReply-relations}

```python
relations: list[ReplyRelation] = Field(default_factory=list)
```
