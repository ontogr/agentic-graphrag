---
title: agrag.common.data_models.record_view.HandleKind
sidebar_label: HandleKind
---

# `agrag.common.data_models.record_view.HandleKind` \{#agrag-common-data_models-record_view-HandleKind}

Bases: <code>StrEnum</code>

The kinds of record that a handle can stand for, by its first letter.

**Attributes:**

- [**ENTITY**](#agrag-common-data_models-record_view-HandleKind-ENTITY) – A matched entity group.
- [**RELATIONSHIP**](#agrag-common-data_models-record_view-HandleKind-RELATIONSHIP) – A stated relation.
- [**CLAIM**](#agrag-common-data_models-record_view-HandleKind-CLAIM) – An extracted claim.
- [**SPAN**](#agrag-common-data_models-record_view-HandleKind-SPAN) – The exact place of a quote or of cited sentences.
- [**PASSAGE**](#agrag-common-data_models-record_view-HandleKind-PASSAGE) – A whole passage.
- [**DOCUMENT**](#agrag-common-data_models-record_view-HandleKind-DOCUMENT) – The current version of a document.

## `CLAIM` \{#agrag-common-data_models-record_view-HandleKind-CLAIM}

```python
CLAIM = 'C'
```

## `DOCUMENT` \{#agrag-common-data_models-record_view-HandleKind-DOCUMENT}

```python
DOCUMENT = 'D'
```

## `ENTITY` \{#agrag-common-data_models-record_view-HandleKind-ENTITY}

```python
ENTITY = 'E'
```

## `PASSAGE` \{#agrag-common-data_models-record_view-HandleKind-PASSAGE}

```python
PASSAGE = 'P'
```

## `RELATIONSHIP` \{#agrag-common-data_models-record_view-HandleKind-RELATIONSHIP}

```python
RELATIONSHIP = 'R'
```

## `SPAN` \{#agrag-common-data_models-record_view-HandleKind-SPAN}

```python
SPAN = 'S'
```
