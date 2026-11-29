---
title: agrag.common.data_models.extraction_reply.ExtractionReply
sidebar_label: ExtractionReply
---

# `agrag.common.data_models.extraction_reply.ExtractionReply` \{#agrag-common-data_models-extraction_reply-ExtractionReply}

Bases: <code>BaseModel</code>

The full reply to one extraction call.

Proposal lists hold items whose type the schema does not declare. A reply
that omits them is valid and carries no proposals.

**Attributes:**

- [**entities**](#agrag-common-data_models-extraction_reply-ExtractionReply-entities) (<code>list\[[ReplyEntity](ReplyEntity.md)\]</code>) – Items with declared entity types.
- [**relations**](#agrag-common-data_models-extraction_reply-ExtractionReply-relations) (<code>list\[[ReplyRelation](ReplyRelation.md)\]</code>) – Items with declared relation types.
- [**proposed_entities**](#agrag-common-data_models-extraction_reply-ExtractionReply-proposed_entities) (<code>list\[[ReplyEntity](ReplyEntity.md)\]</code>) – Items with undeclared entity types.
- [**proposed_relations**](#agrag-common-data_models-extraction_reply-ExtractionReply-proposed_relations) (<code>list\[[ReplyRelation](ReplyRelation.md)\]</code>) – Items with undeclared relation types.

## `entities` \{#agrag-common-data_models-extraction_reply-ExtractionReply-entities}

```python
entities: list[ReplyEntity] = Field(default_factory=list)
```

## `proposed_entities` \{#agrag-common-data_models-extraction_reply-ExtractionReply-proposed_entities}

```python
proposed_entities: list[ReplyEntity] = Field(default_factory=list)
```

## `proposed_relations` \{#agrag-common-data_models-extraction_reply-ExtractionReply-proposed_relations}

```python
proposed_relations: list[ReplyRelation] = Field(default_factory=list)
```

## `relations` \{#agrag-common-data_models-extraction_reply-ExtractionReply-relations}

```python
relations: list[ReplyRelation] = Field(default_factory=list)
```
