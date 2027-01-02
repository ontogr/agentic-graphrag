---
title: agrag.common.data_models.client_work.SubmitOutcome
sidebar_label: SubmitOutcome
---

# `agrag.common.data_models.client_work.SubmitOutcome` \{#agrag-common-data_models-client_work-SubmitOutcome}

Bases: <code>BaseModel</code>

The outcome of one submission.

Check `accepted`, `errors` and `post_commit_failures`, then resubmit
refused items. These fields can all be non-empty: invalid results are
reported beside the ones that were applied.

**Attributes:**

- [**job_id**](#agrag-common-data_models-client_work-SubmitOutcome-job_id) (<code>str | None</code>) – The write job that applies accepted results, or `None` when
  nothing was accepted or the graph applied the work directly.
- [**accepted**](#agrag-common-data_models-client_work-SubmitOutcome-accepted) (<code>int</code>) – How many results passed validation and changed the graph.
- [**errors**](#agrag-common-data_models-client_work-SubmitOutcome-errors) (<code>list\[[WorkResultError](WorkResultError.md)\]</code>) – One entry per refused result.
- [**post_commit_failures**](#agrag-common-data_models-client_work-SubmitOutcome-post_commit_failures) (<code>list\[[PostCommitFailure](PostCommitFailure.md)\]</code>) – One entry per failure after a result was saved.
  The saved result is not undone. For a community report, sending the
  same report again repeats a failed vector copy.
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

## `post_commit_failures` \{#agrag-common-data_models-client_work-SubmitOutcome-post_commit_failures}

```python
post_commit_failures: list[PostCommitFailure] = Field(default_factory=list)
```

## `report` \{#agrag-common-data_models-client_work-SubmitOutcome-report}

```python
report: ExtractionReport | None = None
```
