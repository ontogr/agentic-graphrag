---
title: agrag.common.data_models.record_view.SourceScope
sidebar_label: SourceScope
---

# `agrag.common.data_models.record_view.SourceScope` \{#agrag-common-data_models-record_view-SourceScope}

Bases: <code>StrEnum</code>

How much original text to return for a span or a passage.

**Attributes:**

- [**EXACT**](#agrag-common-data_models-record_view-SourceScope-EXACT) – The words of the span, or the whole passage for a passage.
- [**WINDOW**](#agrag-common-data_models-record_view-SourceScope-WINDOW) – The span with the sentence before it and the one after it.
- [**PASSAGE**](#agrag-common-data_models-record_view-SourceScope-PASSAGE) – The whole passage.
- [**PREVIOUS**](#agrag-common-data_models-record_view-SourceScope-PREVIOUS) – The passage before it in the same version of the document.
- [**NEXT**](#agrag-common-data_models-record_view-SourceScope-NEXT) – The passage after it in the same version of the document.

## `EXACT` \{#agrag-common-data_models-record_view-SourceScope-EXACT}

```python
EXACT = 'exact'
```

## `NEXT` \{#agrag-common-data_models-record_view-SourceScope-NEXT}

```python
NEXT = 'next'
```

## `PASSAGE` \{#agrag-common-data_models-record_view-SourceScope-PASSAGE}

```python
PASSAGE = 'passage'
```

## `PREVIOUS` \{#agrag-common-data_models-record_view-SourceScope-PREVIOUS}

```python
PREVIOUS = 'previous'
```

## `WINDOW` \{#agrag-common-data_models-record_view-SourceScope-WINDOW}

```python
WINDOW = 'window'
```
