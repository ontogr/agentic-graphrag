---
title: agrag.common.data_models.client_work.PostCommitFailure
sidebar_label: PostCommitFailure
---

# `agrag.common.data_models.client_work.PostCommitFailure` \{#agrag-common-data_models-client_work-PostCommitFailure}

Bases: <code>BaseModel</code>

A failure after a result was saved.

The result stays saved. Its follow-up work, such as match questions or the
external vector copy of a community report, may be missing.

**Attributes:**

- [**item_id**](#agrag-common-data_models-client_work-PostCommitFailure-item_id) (<code>str | None</code>) – The submitted item whose result the failed step belongs to, or
  `None` when the failed step follows the whole submission.
- [**failure**](#agrag-common-data_models-client_work-PostCommitFailure-failure) (<code>[StageFailure](../stage_failure/StageFailure.md)</code>) – The failure the post-commit cleanup recorded.

## `failure` \{#agrag-common-data_models-client_work-PostCommitFailure-failure}

```python
failure: StageFailure
```

## `item_id` \{#agrag-common-data_models-client_work-PostCommitFailure-item_id}

```python
item_id: str | None
```
