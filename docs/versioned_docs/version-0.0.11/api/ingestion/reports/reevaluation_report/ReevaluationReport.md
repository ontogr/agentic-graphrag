---
title: agrag.ingestion.reports.reevaluation_report.ReevaluationReport
sidebar_label: ReevaluationReport
---

# `agrag.ingestion.reports.reevaluation_report.ReevaluationReport` \{#agrag-ingestion-reports-reevaluation_report-ReevaluationReport}

Bases: <code>BaseModel</code>

Report from Graph.reevaluate().

**Attributes:**

- [**entities_reevaluated**](#agrag-ingestion-reports-reevaluation_report-ReevaluationReport-entities_reevaluated) (<code>list\[UUID\]</code>) – Input entity ids reevaluated, deduped with
  input order preserved.
- [**matches_added**](#agrag-ingestion-reports-reevaluation_report-ReevaluationReport-matches_added) (<code>list\[[MatchDecision](../../resolved_entities/MatchDecision.md)\]</code>) – Confirmed matches with no active edge, now written.
- [**matches_removed**](#agrag-ingestion-reports-reevaluation_report-ReevaluationReport-matches_removed) (<code>list\[UUID\]</code>) – Ids of active match edges that asking again did not
  confirm, now deactivated.
- [**matches_unverified**](#agrag-ingestion-reports-reevaluation_report-ReevaluationReport-matches_unverified) (<code>list\[UUID\]</code>) – Ids of active match edges whose question has no
  answer yet, left active.
- [**failed_llm_requests**](#agrag-ingestion-reports-reevaluation_report-ReevaluationReport-failed_llm_requests) (<code>int</code>) – Server LLM requests that raised.
- [**questions_asked**](#agrag-ingestion-reports-reevaluation_report-ReevaluationReport-questions_asked) (<code>int</code>) – Questions built, one per entity with similar entities.
- [**questions_answered**](#agrag-ingestion-reports-reevaluation_report-ReevaluationReport-questions_answered) (<code>int</code>) – Questions the server LLM answered.
- [**questions_pending**](#agrag-ingestion-reports-reevaluation_report-ReevaluationReport-questions_pending) (<code>int</code>) – Questions with no answer yet.
- [**unchanged_count**](#agrag-ingestion-reports-reevaluation_report-ReevaluationReport-unchanged_count) (<code>int</code>) – Input entities with no incident added or removed
  edge.
- [**refused_matches**](#agrag-ingestion-reports-reevaluation_report-ReevaluationReport-refused_matches) (<code>int</code>) – Confirmed matches the admission check refused.

## `entities_reevaluated` \{#agrag-ingestion-reports-reevaluation_report-ReevaluationReport-entities_reevaluated}

```python
entities_reevaluated: list[UUID] = Field(default_factory=list)
```

## `failed_llm_requests` \{#agrag-ingestion-reports-reevaluation_report-ReevaluationReport-failed_llm_requests}

```python
failed_llm_requests: int = 0
```

## `matches_added` \{#agrag-ingestion-reports-reevaluation_report-ReevaluationReport-matches_added}

```python
matches_added: list[MatchDecision] = Field(default_factory=list)
```

## `matches_removed` \{#agrag-ingestion-reports-reevaluation_report-ReevaluationReport-matches_removed}

```python
matches_removed: list[UUID] = Field(default_factory=list)
```

## `matches_unverified` \{#agrag-ingestion-reports-reevaluation_report-ReevaluationReport-matches_unverified}

```python
matches_unverified: list[UUID] = Field(default_factory=list)
```

## `questions_answered` \{#agrag-ingestion-reports-reevaluation_report-ReevaluationReport-questions_answered}

```python
questions_answered: int = 0
```

## `questions_asked` \{#agrag-ingestion-reports-reevaluation_report-ReevaluationReport-questions_asked}

```python
questions_asked: int = 0
```

## `questions_pending` \{#agrag-ingestion-reports-reevaluation_report-ReevaluationReport-questions_pending}

```python
questions_pending: int = 0
```

## `refused_matches` \{#agrag-ingestion-reports-reevaluation_report-ReevaluationReport-refused_matches}

```python
refused_matches: int = 0
```

## `unchanged_count` \{#agrag-ingestion-reports-reevaluation_report-ReevaluationReport-unchanged_count}

```python
unchanged_count: int = 0
```
