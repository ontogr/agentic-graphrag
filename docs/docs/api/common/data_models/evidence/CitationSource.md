---
title: agrag.common.data_models.evidence.CitationSource
sidebar_label: CitationSource
---

# `agrag.common.data_models.evidence.CitationSource` \{#agrag-common-data_models-evidence-CitationSource}

Bases: <code>BaseModel</code>

One numbered source shared by passages of the same document version.

**Attributes:**

- [**number**](#agrag-common-data_models-evidence-CitationSource-number) (<code>int</code>) – The marker number in the answer.
- [**evidence_id**](#agrag-common-data_models-evidence-CitationSource-evidence_id) (<code>str</code>) – The fetched evidence that supplies the source details.
- [**title**](#agrag-common-data_models-evidence-CitationSource-title) (<code>str</code>) – The document title, when known.
- [**heading_path**](#agrag-common-data_models-evidence-CitationSource-heading_path) (<code>list\[str\]</code>) – The headings above the first cited passage.
- [**published_at**](#agrag-common-data_models-evidence-CitationSource-published_at) (<code>date | None</code>) – Publication date, when known.
- [**location**](#agrag-common-data_models-evidence-CitationSource-location) (<code>[EvidenceLocation](EvidenceLocation.md) | None</code>) – Source lines or pages, when known.
- [**link**](#agrag-common-data_models-evidence-CitationSource-link) (<code>str | None</code>) – A source URL or a plain local file reference.
- [**version_status**](#agrag-common-data_models-evidence-CitationSource-version_status) (<code>[VersionStatus](VersionStatus.md) | None</code>) – Whether the source belongs to the latest ingest.

## `evidence_id` \{#agrag-common-data_models-evidence-CitationSource-evidence_id}

```python
evidence_id: str
```

## `heading_path` \{#agrag-common-data_models-evidence-CitationSource-heading_path}

```python
heading_path: list[str]
```

## `link` \{#agrag-common-data_models-evidence-CitationSource-link}

```python
link: str | None = None
```

## `location` \{#agrag-common-data_models-evidence-CitationSource-location}

```python
location: EvidenceLocation | None = None
```

## `number` \{#agrag-common-data_models-evidence-CitationSource-number}

```python
number: int
```

## `published_at` \{#agrag-common-data_models-evidence-CitationSource-published_at}

```python
published_at: date | None = None
```

## `title` \{#agrag-common-data_models-evidence-CitationSource-title}

```python
title: str
```

## `version_status` \{#agrag-common-data_models-evidence-CitationSource-version_status}

```python
version_status: VersionStatus | None = None
```
