---
title: agrag.common.data_models.expansion.PassageRef
sidebar_label: PassageRef
---

# `agrag.common.data_models.expansion.PassageRef` \{#agrag-common-data_models-expansion-PassageRef}

Bases: <code>\_Address</code>

A passage, without its text.

**Attributes:**

- [**document_key**](#agrag-common-data_models-expansion-PassageRef-document_key) (<code>str</code>) – The key of its document.
- [**version_id**](#agrag-common-data_models-expansion-PassageRef-version_id) (<code>str | None</code>) – The id of the document version it was read from, when stored.
- [**location**](#agrag-common-data_models-expansion-PassageRef-location) (<code>[EvidenceLocation](../evidence/EvidenceLocation.md)</code>) – Its offsets or pages.
- [**heading_path**](#agrag-common-data_models-expansion-PassageRef-heading_path) (<code>list\[str\]</code>) – The headings above it, from the outermost to the innermost.
- [**version_status**](#agrag-common-data_models-expansion-PassageRef-version_status) (<code>[VersionStatus](../evidence/VersionStatus.md)</code>) – Whether it belongs to the latest ingest of the document.

## `document_key` \{#agrag-common-data_models-expansion-PassageRef-document_key}

```python
document_key: str
```

## `heading_path` \{#agrag-common-data_models-expansion-PassageRef-heading_path}

```python
heading_path: list[str] = Field(default_factory=list)
```

## `id` \{#agrag-common-data_models-expansion-PassageRef-id}

```python
id: str
```

## `kind` \{#agrag-common-data_models-expansion-PassageRef-kind}

```python
kind: Literal[RecordKind.PASSAGE] = RecordKind.PASSAGE
```

## `location` \{#agrag-common-data_models-expansion-PassageRef-location}

```python
location: EvidenceLocation
```

## `stored_id` \{#agrag-common-data_models-expansion-PassageRef-stored_id}

```python
stored_id: str | None = None
```

## `version_id` \{#agrag-common-data_models-expansion-PassageRef-version_id}

```python
version_id: str | None = None
```

## `version_status` \{#agrag-common-data_models-expansion-PassageRef-version_status}

```python
version_status: VersionStatus = VersionStatus.LATEST_INGEST
```
