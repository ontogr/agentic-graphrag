---
title: agrag.common.data_models.client_work.SubmitOutcome
sidebar_label: SubmitOutcome
---

# `agrag.common.data_models.client_work.SubmitOutcome` \{#agrag-common-data_models-client_work-SubmitOutcome}

Bases: <code>BaseModel</code>

The outcome of one submission.

Check `accepted` and `errors` and resubmit refused items. Both can be
non-empty: invalid results are reported beside the ones that were applied.

**Attributes:**

- [**job_id**](#agrag-common-data_models-client_work-SubmitOutcome-job_id) (<code>str | None</code>) – The write job that applies accepted results, or `None` when
  nothing was accepted or the graph applied the work directly.
- [**accepted**](#agrag-common-data_models-client_work-SubmitOutcome-accepted) (<code>int</code>) – How many results passed validation and changed the graph.
- [**errors**](#agrag-common-data_models-client_work-SubmitOutcome-errors) (<code>list\[[WorkResultError](WorkResultError.md)\]</code>) – One entry per refused result.
- [**report**](#agrag-common-data_models-client_work-SubmitOutcome-report) (<code>[ExtractionReport](../dropped/ExtractionReport.md) | None</code>) – The counts of extracted items the applied results saved and
  removed, final because the write finished inside the job. `None`
  for match and community work.

## `accepted` \{#agrag-common-data_models-client_work-SubmitOutcome-accepted}

```python
accepted: int = 0
```

## `errors` \{#agrag-common-data_models-client_work-SubmitOutcome-errors}

```python
errors: list[WorkResultError] = Field(default_factory=list)
```

## `job_id` \{#agrag-common-data_models-client_work-SubmitOutcome-job_id}

```python
job_id: str | None = None
```

## `report` \{#agrag-common-data_models-client_work-SubmitOutcome-report}

```python
report: ExtractionReport | None = None
```
