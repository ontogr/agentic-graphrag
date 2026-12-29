---
title: agrag.common.data_models.evidence.EvidenceSearchHit
sidebar_label: EvidenceSearchHit
---

# `agrag.common.data_models.evidence.EvidenceSearchHit` \{#agrag-common-data_models-evidence-EvidenceSearchHit}

Bases: <code>BaseModel</code>

One visible passage found by search.

**Attributes:**

- [**evidence_id**](#agrag-common-data_models-evidence-EvidenceSearchHit-evidence_id) (<code>str</code>) – The evidence id of the passage. Pass it to fetch and
  check_citations.
- [**document_key**](#agrag-common-data_models-evidence-EvidenceSearchHit-document_key) (<code>str</code>) – The key of the document the passage belongs to.
- [**title**](#agrag-common-data_models-evidence-EvidenceSearchHit-title) (<code>str</code>) – The title of that document.
- [**published_at**](#agrag-common-data_models-evidence-EvidenceSearchHit-published_at) (<code>date | None</code>) – The publication date of that document, when available.
- [**content_hash**](#agrag-common-data_models-evidence-EvidenceSearchHit-content_hash) (<code>str</code>) – The full sha256 content hash of the current version.
- [**version_id**](#agrag-common-data_models-evidence-EvidenceSearchHit-version_id) (<code>str | None</code>) – The id of that version. It also changes when the same content
  is stored with another section structure or schema.
- [**location**](#agrag-common-data_models-evidence-EvidenceSearchHit-location) (<code>[EvidenceLocation](EvidenceLocation.md)</code>) – The offsets or pages of the passage. The passage is a whole
  chunk, so the range can be wider than the text that matched.
- [**heading_path**](#agrag-common-data_models-evidence-EvidenceSearchHit-heading_path) (<code>list\[str\]</code>) – The headings above the passage, from the outermost to the
  innermost. Empty when the passage has none.
- [**text**](#agrag-common-data_models-evidence-EvidenceSearchHit-text) (<code>str</code>) – The whole passage text.
- [**score**](#agrag-common-data_models-evidence-EvidenceSearchHit-score) (<code>float</code>) – An ordering value. Higher scores rank first within one result. A
  score is not a confidence, and it is not a probability that the
  passage supports a claim. Its scale depends on the legs that found
  the passage.
- [**legs**](#agrag-common-data_models-evidence-EvidenceSearchHit-legs) (<code>list\[[EvidenceSearchLeg](EvidenceSearchLeg.md)\]</code>) – The legs that found the passage.
- [**run**](#agrag-common-data_models-evidence-EvidenceSearchHit-run) (<code>[DocumentRunStatus](../document_run/DocumentRunStatus.md) | None</code>) – The run that saves the document, or None when it has none or when
  `EvidenceSearchResult.failures` names `run_status`. The status
  gives the chunks done, left and failed, so a reader can tell whether
  the document is still being saved.

## `content_hash` \{#agrag-common-data_models-evidence-EvidenceSearchHit-content_hash}

```python
content_hash: str
```

## `document_key` \{#agrag-common-data_models-evidence-EvidenceSearchHit-document_key}

```python
document_key: str
```

## `evidence_id` \{#agrag-common-data_models-evidence-EvidenceSearchHit-evidence_id}

```python
evidence_id: str
```

## `heading_path` \{#agrag-common-data_models-evidence-EvidenceSearchHit-heading_path}

```python
heading_path: list[str] = Field(default_factory=list)
```

## `legs` \{#agrag-common-data_models-evidence-EvidenceSearchHit-legs}

```python
legs: list[EvidenceSearchLeg]
```

## `location` \{#agrag-common-data_models-evidence-EvidenceSearchHit-location}

```python
location: EvidenceLocation
```

## `published_at` \{#agrag-common-data_models-evidence-EvidenceSearchHit-published_at}

```python
published_at: date | None = None
```

## `run` \{#agrag-common-data_models-evidence-EvidenceSearchHit-run}

```python
run: DocumentRunStatus | None = None
```

## `score` \{#agrag-common-data_models-evidence-EvidenceSearchHit-score}

```python
score: float
```

## `text` \{#agrag-common-data_models-evidence-EvidenceSearchHit-text}

```python
text: str
```

## `title` \{#agrag-common-data_models-evidence-EvidenceSearchHit-title}

```python
title: str
```

## `version_id` \{#agrag-common-data_models-evidence-EvidenceSearchHit-version_id}

```python
version_id: str | None = None
```
