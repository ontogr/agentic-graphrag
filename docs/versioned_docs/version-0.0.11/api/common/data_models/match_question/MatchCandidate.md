---
title: agrag.common.data_models.match_question.MatchCandidate
sidebar_label: MatchCandidate
---

# `agrag.common.data_models.match_question.MatchCandidate` \{#agrag-common-data_models-match_question-MatchCandidate}

Bases: <code>BaseModel</code>

One entity on a question's list.

**Attributes:**

- [**entity_id**](#agrag-common-data_models-match_question-MatchCandidate-entity_id) (<code>UUID</code>) – The candidate entity.
- [**similarity**](#agrag-common-data_models-match_question-MatchCandidate-similarity) (<code>float</code>) – Cosine similarity of the two names, which orders the list.

## `entity_id` \{#agrag-common-data_models-match_question-MatchCandidate-entity_id}

```python
entity_id: UUID
```

## `similarity` \{#agrag-common-data_models-match_question-MatchCandidate-similarity}

```python
similarity: float
```
