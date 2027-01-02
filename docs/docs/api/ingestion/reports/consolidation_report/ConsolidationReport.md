---
title: agrag.ingestion.reports.consolidation_report.ConsolidationReport
sidebar_label: ConsolidationReport
---

# `agrag.ingestion.reports.consolidation_report.ConsolidationReport` \{#agrag-ingestion-reports-consolidation_report-ConsolidationReport}

Bases: <code>BaseModel</code>

Report from Graph.consolidate().

**Attributes:**

- [**would_match**](#agrag-ingestion-reports-consolidation_report-ConsolidationReport-would_match) (<code>list\[[MatchDecision](../../resolved_entities/MatchDecision.md)\]</code>) – Matches the server LLM chose in this pass, whether applied
  or not.
- [**applied**](#agrag-ingestion-reports-consolidation_report-ConsolidationReport-applied) (<code>bool</code>) – Whether the matches were applied.
- [**failures**](#agrag-ingestion-reports-consolidation_report-ConsolidationReport-failures) (<code>list\[[StageFailure](../../../common/data_models/stage_failure/StageFailure.md)\]</code>) – Failures reading the candidates of an entity, which that
  entity then skips, and failures writing a match graph or
  rebuilding resolved entities. Only the candidate read failures
  appear when apply is False.
- [**questions_asked**](#agrag-ingestion-reports-consolidation_report-ConsolidationReport-questions_asked) (<code>int</code>) – Questions built, one per entity with similar entities.
- [**questions_answered**](#agrag-ingestion-reports-consolidation_report-ConsolidationReport-questions_answered) (<code>int</code>) – Questions the server LLM answered.
- [**questions_pending**](#agrag-ingestion-reports-consolidation_report-ConsolidationReport-questions_pending) (<code>int</code>) – Questions open in the graph after the call, counted as
  the pending work list counts them, re-evaluations included. Questions
  about similar names are not counted while a question about equal
  names is open. A dry run stores nothing, so it reports the questions
  that were open before the call.
- [**failed_llm_requests**](#agrag-ingestion-reports-consolidation_report-ConsolidationReport-failed_llm_requests) (<code>int</code>) – Server LLM requests that raised. Their questions
  stay pending and nothing is merged for them.
- [**refused_matches**](#agrag-ingestion-reports-consolidation_report-ConsolidationReport-refused_matches) (<code>int</code>) – Confirmed matches the admission check refused.

## `applied` \{#agrag-ingestion-reports-consolidation_report-ConsolidationReport-applied}

```python
applied: bool = False
```

## `failed_llm_requests` \{#agrag-ingestion-reports-consolidation_report-ConsolidationReport-failed_llm_requests}

```python
failed_llm_requests: int = 0
```

## `failures` \{#agrag-ingestion-reports-consolidation_report-ConsolidationReport-failures}

```python
failures: list[StageFailure] = Field(default_factory=list)
```

## `questions_answered` \{#agrag-ingestion-reports-consolidation_report-ConsolidationReport-questions_answered}

```python
questions_answered: int = 0
```

## `questions_asked` \{#agrag-ingestion-reports-consolidation_report-ConsolidationReport-questions_asked}

```python
questions_asked: int = 0
```

## `questions_pending` \{#agrag-ingestion-reports-consolidation_report-ConsolidationReport-questions_pending}

```python
questions_pending: int = 0
```

## `refused_matches` \{#agrag-ingestion-reports-consolidation_report-ConsolidationReport-refused_matches}

```python
refused_matches: int = 0
```

## `would_match` \{#agrag-ingestion-reports-consolidation_report-ConsolidationReport-would_match}

```python
would_match: list[MatchDecision] = Field(default_factory=list)
```
