---
title: agrag.ingestion.client_work.matches.MatchResult
sidebar_label: MatchResult
---

# `agrag.ingestion.client_work.matches.MatchResult` \{#agrag-ingestion-client_work-matches-MatchResult}

Bases: <code>BaseModel</code>

A client verdict on one stored pair.

**Attributes:**

- [**model_config**](#agrag-ingestion-client_work-matches-MatchResult-model_config) –
- [**reasoning**](#agrag-ingestion-client_work-matches-MatchResult-reasoning) (<code>str</code>) –
- [**verdict**](#agrag-ingestion-client_work-matches-MatchResult-verdict) (<code>Literal['match', 'no_match', 'uncertain']</code>) –

## `model_config` \{#agrag-ingestion-client_work-matches-MatchResult-model_config}

```python
model_config = ConfigDict(extra='forbid')
```

## `reasoning` \{#agrag-ingestion-client_work-matches-MatchResult-reasoning}

```python
reasoning: str = ''
```

## `verdict` \{#agrag-ingestion-client_work-matches-MatchResult-verdict}

```python
verdict: Literal['match', 'no_match', 'uncertain']
```
