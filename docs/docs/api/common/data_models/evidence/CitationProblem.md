---
title: agrag.common.data_models.evidence.CitationProblem
sidebar_label: CitationProblem
---

# `agrag.common.data_models.evidence.CitationProblem` \{#agrag-common-data_models-evidence-CitationProblem}

Bases: <code>BaseModel</code>

A rejected citation and the action a caller can take to fix it.

**Attributes:**

- [**evidence_id**](#agrag-common-data_models-evidence-CitationProblem-evidence_id) (<code>str</code>) – The rejected id or malformed bracket token.
- [**verdict**](#agrag-common-data_models-evidence-CitationProblem-verdict) (<code>[CitationVerdict](CitationVerdict.md)</code>) – Why the citation was rejected.
- [**next_step**](#agrag-common-data_models-evidence-CitationProblem-next_step) (<code>str</code>) – How to repair or retry the citation.

## `evidence_id` \{#agrag-common-data_models-evidence-CitationProblem-evidence_id}

```python
evidence_id: str
```

## `next_step` \{#agrag-common-data_models-evidence-CitationProblem-next_step}

```python
next_step: str
```

## `verdict` \{#agrag-common-data_models-evidence-CitationProblem-verdict}

```python
verdict: CitationVerdict
```
