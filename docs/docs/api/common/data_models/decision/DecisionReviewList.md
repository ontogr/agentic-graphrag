---
title: agrag.common.data_models.decision.DecisionReviewList
sidebar_label: DecisionReviewList
---

# `agrag.common.data_models.decision.DecisionReviewList` \{#agrag-common-data_models-decision-DecisionReviewList}

Bases: <code>BaseModel</code>

A bounded project-scoped page of decisions requiring review.

**Attributes:**

- [**decisions**](#agrag-common-data_models-decision-DecisionReviewList-decisions) (<code>list\[[Decision](Decision-ref.md)\]</code>) – The decisions of this page, newest first.
- [**decision_count**](#agrag-common-data_models-decision-DecisionReviewList-decision_count) (<code>int</code>) – The number of decisions that need review, across all pages.
- [**truncated**](#agrag-common-data_models-decision-DecisionReviewList-truncated) (<code>bool</code>) – Whether more decisions follow this page.
- [**next_offset**](#agrag-common-data_models-decision-DecisionReviewList-next_offset) (<code>int | None</code>) – The `offset` that fetches the next page, or None.

## `decision_count` \{#agrag-common-data_models-decision-DecisionReviewList-decision_count}

```python
decision_count: int = 0
```

## `decisions` \{#agrag-common-data_models-decision-DecisionReviewList-decisions}

```python
decisions: list[Decision] = Field(default_factory=list)
```

## `model_config` \{#agrag-common-data_models-decision-DecisionReviewList-model_config}

```python
model_config = ConfigDict(frozen=True)
```

## `next_offset` \{#agrag-common-data_models-decision-DecisionReviewList-next_offset}

```python
next_offset: int | None = None
```

## `truncated` \{#agrag-common-data_models-decision-DecisionReviewList-truncated}

```python
truncated: bool = False
```
