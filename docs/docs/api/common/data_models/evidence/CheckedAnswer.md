---
title: agrag.common.data_models.evidence.CheckedAnswer
sidebar_label: CheckedAnswer
---

# `agrag.common.data_models.evidence.CheckedAnswer` \{#agrag-common-data_models-evidence-CheckedAnswer}

Bases: <code>BaseModel</code>

The rendered answer, citation checks and machine-readable summary.

**Attributes:**

- [**answer_markdown**](#agrag-common-data_models-evidence-CheckedAnswer-answer_markdown) (<code>str | None</code>) – Answer with numbered citations and a source list.
  None when any citation has a problem.
- [**summary**](#agrag-common-data_models-evidence-CheckedAnswer-summary) (<code>[CitationSummary](CitationSummary.md)</code>) – Question, answer status, uncited sentences and source details.
- [**checks**](#agrag-common-data_models-evidence-CheckedAnswer-checks) (<code>list\[[CitationCheck](CitationCheck.md)\]</code>) – Verdicts for the distinct evidence ids in the draft.
- [**problems**](#agrag-common-data_models-evidence-CheckedAnswer-problems) (<code>list\[[CitationProblem](CitationProblem.md)\]</code>) – Rejected ids and malformed bracket tokens with repair steps.
- [**truncated**](#agrag-common-data_models-evidence-CheckedAnswer-truncated) (<code>int</code>) – The number of sources dropped to meet the response limit.

## `answer_markdown` \{#agrag-common-data_models-evidence-CheckedAnswer-answer_markdown}

```python
answer_markdown: str | None = None
```

## `checks` \{#agrag-common-data_models-evidence-CheckedAnswer-checks}

```python
checks: list[CitationCheck]
```

## `problems` \{#agrag-common-data_models-evidence-CheckedAnswer-problems}

```python
problems: list[CitationProblem]
```

## `summary` \{#agrag-common-data_models-evidence-CheckedAnswer-summary}

```python
summary: CitationSummary
```

## `truncated` \{#agrag-common-data_models-evidence-CheckedAnswer-truncated}

```python
truncated: int = 0
```
