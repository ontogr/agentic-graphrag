---
title: agrag.common.data_models.client_work.PostCommitFailure
sidebar_label: PostCommitFailure
---

# `agrag.common.data_models.client_work.PostCommitFailure` \{#agrag-common-data_models-client_work-PostCommitFailure}

Bases: <code>BaseModel</code>

A failure after an accepted result was saved.

The result stays saved and counts as accepted. Its follow-up work, such as
match questions, may be missing.

**Attributes:**

- [**item_id**](#agrag-common-data_models-client_work-PostCommitFailure-item_id) (<code>str</code>) – The submitted item whose result was saved before the failure.
- [**failure**](#agrag-common-data_models-client_work-PostCommitFailure-failure) (<code>[StageFailure](../stage_failure/StageFailure.md)</code>) – The failure the post-commit cleanup recorded.

## `failure` \{#agrag-common-data_models-client_work-PostCommitFailure-failure}

```python
failure: StageFailure
```

## `item_id` \{#agrag-common-data_models-client_work-PostCommitFailure-item_id}

```python
item_id: str
```
