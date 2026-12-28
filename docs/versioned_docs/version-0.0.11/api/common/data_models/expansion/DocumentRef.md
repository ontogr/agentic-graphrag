---
title: agrag.common.data_models.expansion.DocumentRef
sidebar_label: DocumentRef
---

# `agrag.common.data_models.expansion.DocumentRef` \{#agrag-common-data_models-expansion-DocumentRef}

Bases: <code>\_Address</code>

One version of a document. It cannot be expanded.

**Attributes:**

- [**title**](#agrag-common-data_models-expansion-DocumentRef-title) (<code>str</code>) – The title of the document.
- [**content_hash**](#agrag-common-data_models-expansion-DocumentRef-content_hash) (<code>str</code>) – The content hash of the version.
- [**version_id**](#agrag-common-data_models-expansion-DocumentRef-version_id) (<code>str | None</code>) – The id of the version, when stored.
- [**version_status**](#agrag-common-data_models-expansion-DocumentRef-version_status) (<code>[VersionStatus](../evidence/VersionStatus.md)</code>) – Whether this is the latest ingest.

## `content_hash` \{#agrag-common-data_models-expansion-DocumentRef-content_hash}

```python
content_hash: str
```

## `id` \{#agrag-common-data_models-expansion-DocumentRef-id}

```python
id: str
```

## `kind` \{#agrag-common-data_models-expansion-DocumentRef-kind}

```python
kind: Literal[RecordKind.DOCUMENT] = RecordKind.DOCUMENT
```

## `stored_id` \{#agrag-common-data_models-expansion-DocumentRef-stored_id}

```python
stored_id: str | None = None
```

## `title` \{#agrag-common-data_models-expansion-DocumentRef-title}

```python
title: str
```

## `version_id` \{#agrag-common-data_models-expansion-DocumentRef-version_id}

```python
version_id: str | None
```

## `version_status` \{#agrag-common-data_models-expansion-DocumentRef-version_status}

```python
version_status: VersionStatus
```
