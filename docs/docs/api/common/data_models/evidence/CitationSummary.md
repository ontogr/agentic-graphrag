---
title: agrag.common.data_models.evidence.CitationSummary
sidebar_label: CitationSummary
---

# `agrag.common.data_models.evidence.CitationSummary` \{#agrag-common-data_models-evidence-CitationSummary}

Bases: <code>BaseModel</code>

The answer status, uncited sentences and numbered source details.

**Attributes:**

- [**question**](#agrag-common-data_models-evidence-CitationSummary-question) (<code>str</code>) – The caller's question, copied verbatim.
- [**answer_status**](#agrag-common-data_models-evidence-CitationSummary-answer_status) (<code>Literal['answered', 'partial', 'not_found']</code>) – Whether all, some or none of the draft has citations.
- [**uncited_sentences**](#agrag-common-data_models-evidence-CitationSummary-uncited_sentences) (<code>list\[str\]</code>) – Draft sentences without a valid citation.
- [**sources**](#agrag-common-data_models-evidence-CitationSummary-sources) (<code>list\[[CitationSource](CitationSource.md)\]</code>) – Source details in the order first cited in the answer.

## `answer_status` \{#agrag-common-data_models-evidence-CitationSummary-answer_status}

```python
answer_status: Literal['answered', 'partial', 'not_found']
```

## `question` \{#agrag-common-data_models-evidence-CitationSummary-question}

```python
question: str
```

## `sources` \{#agrag-common-data_models-evidence-CitationSummary-sources}

```python
sources: list[CitationSource] = Field(default_factory=list)
```

## `uncited_sentences` \{#agrag-common-data_models-evidence-CitationSummary-uncited_sentences}

```python
uncited_sentences: list[str]
```
