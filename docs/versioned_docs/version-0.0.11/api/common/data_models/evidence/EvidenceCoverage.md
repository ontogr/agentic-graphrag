---
title: agrag.common.data_models.evidence.EvidenceCoverage
sidebar_label: EvidenceCoverage
---

# `agrag.common.data_models.evidence.EvidenceCoverage` \{#agrag-common-data_models-evidence-EvidenceCoverage}

Bases: <code>StrEnum</code>

How far a search read the candidates of its indexes.

It does not say whether more passages follow the returned hits. See
`EvidenceSearchResult.has_more` for that.

**Attributes:**

- [**EXHAUSTED**](#agrag-common-data_models-evidence-EvidenceCoverage-EXHAUSTED) – Every leg ran, and each index returned fewer candidates than
  the search asked for. The semantic leg covers only passages with a
  stored embedding, and an approximate vector index can still miss one.
- [**CEILING**](#agrag-common-data_models-evidence-EvidenceCoverage-CEILING) – Every leg ran, and at least one index returned as many
  candidates as the search may ask for. More passages may match.
  Nothing shows whether they do.
- [**INTERRUPTED**](#agrag-common-data_models-evidence-EvidenceCoverage-INTERRUPTED) – A leg failed or could not run, so its passages are unknown.
  `EvidenceSearchResult.failures` names it.
- [**UNKNOWN**](#agrag-common-data_models-evidence-EvidenceCoverage-UNKNOWN) – The search stopped before it read an index, or the query had no
  terms for a lexical search. The result says nothing about the
  passages.

## `CEILING` \{#agrag-common-data_models-evidence-EvidenceCoverage-CEILING}

```python
CEILING = 'ceiling'
```

## `EXHAUSTED` \{#agrag-common-data_models-evidence-EvidenceCoverage-EXHAUSTED}

```python
EXHAUSTED = 'exhausted'
```

## `INTERRUPTED` \{#agrag-common-data_models-evidence-EvidenceCoverage-INTERRUPTED}

```python
INTERRUPTED = 'interrupted'
```

## `UNKNOWN` \{#agrag-common-data_models-evidence-EvidenceCoverage-UNKNOWN}

```python
UNKNOWN = 'unknown'
```
