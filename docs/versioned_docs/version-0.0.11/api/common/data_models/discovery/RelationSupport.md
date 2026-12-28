---
title: agrag.common.data_models.discovery.RelationSupport
sidebar_label: RelationSupport
---

# `agrag.common.data_models.discovery.RelationSupport` \{#agrag-common-data_models-discovery-RelationSupport}

Bases: <code>[SupportingPassage](../entity_search/SupportingPassage.md)</code>

A current passage that states a relation.

**Attributes:**

- [**version_id**](#agrag-common-data_models-discovery-RelationSupport-version_id) (<code>str | None</code>) – The id of the document version the passage was read from, or
  None when the graph stores none.
- [**quote_source**](#agrag-common-data_models-discovery-RelationSupport-quote_source) (<code>[ClaimSource](../claim/ClaimSource.md)</code>) – Where the quote stands in the document. The whole passage
  when the quote is missing or does not occur exactly once.

## `document_key` \{#agrag-common-data_models-discovery-RelationSupport-document_key}

```python
document_key: str
```

## `evidence_id` \{#agrag-common-data_models-discovery-RelationSupport-evidence_id}

```python
evidence_id: str
```

## `heading_path` \{#agrag-common-data_models-discovery-RelationSupport-heading_path}

```python
heading_path: list[str] = Field(default_factory=list)
```

## `location` \{#agrag-common-data_models-discovery-RelationSupport-location}

```python
location: EvidenceLocation
```

## `quote` \{#agrag-common-data_models-discovery-RelationSupport-quote}

```python
quote: str | None = None
```

## `quote_source` \{#agrag-common-data_models-discovery-RelationSupport-quote_source}

```python
quote_source: ClaimSource
```

## `version_id` \{#agrag-common-data_models-discovery-RelationSupport-version_id}

```python
version_id: str | None = None
```
