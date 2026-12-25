---
title: agrag.common.data_models.inspection.EntityMention
sidebar_label: EntityMention
---

# `agrag.common.data_models.inspection.EntityMention` \{#agrag-common-data_models-inspection-EntityMention}

Bases: <code>[SupportingPassage](../entity_search/SupportingPassage.md)</code>

A current passage that mentions an entity. It need not state a relation.

**Attributes:**

- [**version_id**](#agrag-common-data_models-inspection-EntityMention-version_id) (<code>str | None</code>) – The id of the document version the passage was read from, or
  None when the graph stores none.
- [**member_id**](#agrag-common-data_models-inspection-EntityMention-member_id) (<code>str</code>) – The stored entity that the passage mentions.

## `document_key` \{#agrag-common-data_models-inspection-EntityMention-document_key}

```python
document_key: str
```

## `evidence_id` \{#agrag-common-data_models-inspection-EntityMention-evidence_id}

```python
evidence_id: str
```

## `heading_path` \{#agrag-common-data_models-inspection-EntityMention-heading_path}

```python
heading_path: list[str] = Field(default_factory=list)
```

## `location` \{#agrag-common-data_models-inspection-EntityMention-location}

```python
location: EvidenceLocation
```

## `member_id` \{#agrag-common-data_models-inspection-EntityMention-member_id}

```python
member_id: str
```

## `quote` \{#agrag-common-data_models-inspection-EntityMention-quote}

```python
quote: str | None = None
```

## `version_id` \{#agrag-common-data_models-inspection-EntityMention-version_id}

```python
version_id: str | None = None
```
