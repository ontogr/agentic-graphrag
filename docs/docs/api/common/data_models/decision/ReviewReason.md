---
title: agrag.common.data_models.decision.ReviewReason
sidebar_label: ReviewReason
---

# `agrag.common.data_models.decision.ReviewReason` \{#agrag-common-data_models-decision-ReviewReason}

Bases: <code>StrEnum</code>

Why a decision needs review.

`consulted_source_changed` means a document the decision read while
deciding, but did not cite, changed or was removed. `source_metadata_changed`
means a cited document was re-ingested with only its header values changed,
such as YAML front matter.

**Attributes:**

- [**CONSULTED_SOURCE_CHANGED**](#agrag-common-data_models-decision-ReviewReason-CONSULTED_SOURCE_CHANGED) –
- [**DEPENDENCY_REVIEW**](#agrag-common-data_models-decision-ReviewReason-DEPENDENCY_REVIEW) –
- [**SOURCE_CHANGED**](#agrag-common-data_models-decision-ReviewReason-SOURCE_CHANGED) –
- [**SOURCE_CHANGED_DURING_RECORDING**](#agrag-common-data_models-decision-ReviewReason-SOURCE_CHANGED_DURING_RECORDING) –
- [**SOURCE_METADATA_CHANGED**](#agrag-common-data_models-decision-ReviewReason-SOURCE_METADATA_CHANGED) –
- [**SOURCE_REMOVED**](#agrag-common-data_models-decision-ReviewReason-SOURCE_REMOVED) –

## `CONSULTED_SOURCE_CHANGED` \{#agrag-common-data_models-decision-ReviewReason-CONSULTED_SOURCE_CHANGED}

```python
CONSULTED_SOURCE_CHANGED = 'consulted_source_changed'
```

## `DEPENDENCY_REVIEW` \{#agrag-common-data_models-decision-ReviewReason-DEPENDENCY_REVIEW}

```python
DEPENDENCY_REVIEW = 'dependency_review'
```

## `SOURCE_CHANGED` \{#agrag-common-data_models-decision-ReviewReason-SOURCE_CHANGED}

```python
SOURCE_CHANGED = 'source_changed'
```

## `SOURCE_CHANGED_DURING_RECORDING` \{#agrag-common-data_models-decision-ReviewReason-SOURCE_CHANGED_DURING_RECORDING}

```python
SOURCE_CHANGED_DURING_RECORDING = 'source_changed_during_recording'
```

## `SOURCE_METADATA_CHANGED` \{#agrag-common-data_models-decision-ReviewReason-SOURCE_METADATA_CHANGED}

```python
SOURCE_METADATA_CHANGED = 'source_metadata_changed'
```

## `SOURCE_REMOVED` \{#agrag-common-data_models-decision-ReviewReason-SOURCE_REMOVED}

```python
SOURCE_REMOVED = 'source_removed'
```
