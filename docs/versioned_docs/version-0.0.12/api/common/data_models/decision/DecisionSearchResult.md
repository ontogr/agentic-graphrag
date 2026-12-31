---
title: agrag.common.data_models.decision.DecisionSearchResult
sidebar_label: DecisionSearchResult
---

# `agrag.common.data_models.decision.DecisionSearchResult` \{#agrag-common-data_models-decision-DecisionSearchResult}

Bases: <code>BaseModel</code>

The precedent hits of one decision search.

**Attributes:**

- [**hits**](#agrag-common-data_models-decision-DecisionSearchResult-hits) (<code>list\[[DecisionHit](DecisionHit.md)\]</code>) – The matching decisions, at most the requested limit.

## `hits` \{#agrag-common-data_models-decision-DecisionSearchResult-hits}

```python
hits: list[DecisionHit] = Field(default_factory=list)
```

## `model_config` \{#agrag-common-data_models-decision-DecisionSearchResult-model_config}

```python
model_config = ConfigDict(frozen=True)
```
