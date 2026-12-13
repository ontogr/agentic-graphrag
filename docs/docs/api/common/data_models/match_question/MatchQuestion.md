---
title: agrag.common.data_models.match_question.MatchQuestion
sidebar_label: MatchQuestion
---

# `agrag.common.data_models.match_question.MatchQuestion` \{#agrag-common-data_models-match_question-MatchQuestion}

Bases: <code>BaseModel</code>

Which of the listed entities are the same thing as one entity.

**Attributes:**

- [**entity_id**](#agrag-common-data_models-match_question-MatchQuestion-entity_id) (<code>UUID</code>) – The entity that asks.
- [**candidates**](#agrag-common-data_models-match_question-MatchQuestion-candidates) (<code>list\[[MatchCandidate](MatchCandidate.md)\]</code>) – The similar entities of its type, at most six from a search.

## `candidates` \{#agrag-common-data_models-match_question-MatchQuestion-candidates}

```python
candidates: list[MatchCandidate] = Field(min_length=1)
```

## `entity_id` \{#agrag-common-data_models-match_question-MatchQuestion-entity_id}

```python
entity_id: UUID
```
