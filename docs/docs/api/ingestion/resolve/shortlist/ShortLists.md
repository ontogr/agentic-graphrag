---
title: agrag.ingestion.resolve.shortlist.ShortLists
sidebar_label: ShortLists
---

# `agrag.ingestion.resolve.shortlist.ShortLists` \{#agrag-ingestion-resolve-shortlist-ShortLists}

```python
ShortLists(questions:list[MatchQuestion] = list(), near_identical:list[MatchDecision] = list(), failures:list[StageFailure] = list()) -> None
```

The questions to ask and the matches that need none.

**Attributes:**

- [**questions**](#agrag-ingestion-resolve-shortlist-ShortLists-questions) (<code>list\[[MatchQuestion](../../../common/data_models/match_question/MatchQuestion.md)\]</code>) – One per entity with a non-empty list, in the input order.
- [**near_identical**](#agrag-ingestion-resolve-shortlist-ShortLists-near_identical) (<code>list\[[MatchDecision](../../resolved_entities/MatchDecision.md)\]</code>) – Matches between near-identical names.
- [**failures**](#agrag-ingestion-resolve-shortlist-ShortLists-failures) (<code>list\[[StageFailure](../../../common/data_models/stage_failure/StageFailure.md)\]</code>) – Entities whose search failed. They get no question.

## `failures` \{#agrag-ingestion-resolve-shortlist-ShortLists-failures}

```python
failures: list[StageFailure] = field(default_factory=list)
```

## `near_identical` \{#agrag-ingestion-resolve-shortlist-ShortLists-near_identical}

```python
near_identical: list[MatchDecision] = field(default_factory=list)
```

## `questions` \{#agrag-ingestion-resolve-shortlist-ShortLists-questions}

```python
questions: list[MatchQuestion] = field(default_factory=list)
```
