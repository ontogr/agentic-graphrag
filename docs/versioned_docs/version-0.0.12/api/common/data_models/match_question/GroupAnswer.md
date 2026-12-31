---
title: agrag.common.data_models.match_question.GroupAnswer
sidebar_label: GroupAnswer
---

# `agrag.common.data_models.match_question.GroupAnswer` \{#agrag-common-data_models-match_question-GroupAnswer}

Bases: <code>BaseModel</code>

A client answer: the numbers of a question, sorted by what they name.

**Attributes:**

- [**groups**](#agrag-common-data_models-match_question-GroupAnswer-groups) (<code>list\[list\[int\]\]</code>) –
- [**model_config**](#agrag-common-data_models-match_question-GroupAnswer-model_config) –
- [**uncertain**](#agrag-common-data_models-match_question-GroupAnswer-uncertain) (<code>list\[int\]</code>) –

## `groups` \{#agrag-common-data_models-match_question-GroupAnswer-groups}

```python
groups: list[list[int]]
```

## `model_config` \{#agrag-common-data_models-match_question-GroupAnswer-model_config}

```python
model_config = ConfigDict(extra='forbid')
```

## `uncertain` \{#agrag-common-data_models-match_question-GroupAnswer-uncertain}

```python
uncertain: list[int] = Field(default_factory=list)
```
