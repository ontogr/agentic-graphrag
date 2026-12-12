---
title: agrag.common.data_models.decision.SupportStaleness
sidebar_label: SupportStaleness
---

# `agrag.common.data_models.decision.SupportStaleness` \{#agrag-common-data_models-decision-SupportStaleness}

Bases: <code>StrEnum</code>

Whether a document support's cited passage still reads the same.

`current` means the cited version is still the stored version.
`document_changed_passage_unchanged` means the document changed, or its
header values changed, but the cited passage is still in the document.
`passage_changed` means the cited passage is no longer in the document.
`source_removed` means the document was deleted or purged.

**Attributes:**

- [**CURRENT**](#agrag-common-data_models-decision-SupportStaleness-CURRENT) –
- [**DOCUMENT_CHANGED_PASSAGE_UNCHANGED**](#agrag-common-data_models-decision-SupportStaleness-DOCUMENT_CHANGED_PASSAGE_UNCHANGED) –
- [**PASSAGE_CHANGED**](#agrag-common-data_models-decision-SupportStaleness-PASSAGE_CHANGED) –
- [**SOURCE_REMOVED**](#agrag-common-data_models-decision-SupportStaleness-SOURCE_REMOVED) –

## `CURRENT` \{#agrag-common-data_models-decision-SupportStaleness-CURRENT}

```python
CURRENT = 'current'
```

## `DOCUMENT_CHANGED_PASSAGE_UNCHANGED` \{#agrag-common-data_models-decision-SupportStaleness-DOCUMENT_CHANGED_PASSAGE_UNCHANGED}

```python
DOCUMENT_CHANGED_PASSAGE_UNCHANGED = 'document_changed_passage_unchanged'
```

## `PASSAGE_CHANGED` \{#agrag-common-data_models-decision-SupportStaleness-PASSAGE_CHANGED}

```python
PASSAGE_CHANGED = 'passage_changed'
```

## `SOURCE_REMOVED` \{#agrag-common-data_models-decision-SupportStaleness-SOURCE_REMOVED}

```python
SOURCE_REMOVED = 'source_removed'
```
