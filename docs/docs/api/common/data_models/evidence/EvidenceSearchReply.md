---
title: agrag.common.data_models.evidence.EvidenceSearchReply
sidebar_label: EvidenceSearchReply
---

# `agrag.common.data_models.evidence.EvidenceSearchReply` \{#agrag-common-data_models-evidence-EvidenceSearchReply}

Bases: <code>[EvidenceSearchResult](EvidenceSearchResult.md)</code>

A search result as a tool reply, with the owner's embedding readiness.

**Attributes:**

- [**embedding**](#agrag-common-data_models-evidence-EvidenceSearchReply-embedding) (<code>[OwnerReadinessState](../owner_readiness/OwnerReadinessState.md)</code>) – The embedding readiness of the owner that ran the search.

## `coverage` \{#agrag-common-data_models-evidence-EvidenceSearchReply-coverage}

```python
coverage: EvidenceCoverage = EvidenceCoverage.UNKNOWN
```

## `embedding` \{#agrag-common-data_models-evidence-EvidenceSearchReply-embedding}

```python
embedding: OwnerReadinessState
```

## `failures` \{#agrag-common-data_models-evidence-EvidenceSearchReply-failures}

```python
failures: list[LegFailure] = Field(default_factory=list)
```

## `has_more` \{#agrag-common-data_models-evidence-EvidenceSearchReply-has_more}

```python
has_more: bool = False
```

## `hits` \{#agrag-common-data_models-evidence-EvidenceSearchReply-hits}

```python
hits: list[EvidenceSearchHit] = Field(default_factory=list)
```

## `index_state` \{#agrag-common-data_models-evidence-EvidenceSearchReply-index_state}

```python
index_state: IndexState | None = None
```

## `next_cursor` \{#agrag-common-data_models-evidence-EvidenceSearchReply-next_cursor}

```python
next_cursor: str | None = None
```

## `reranked` \{#agrag-common-data_models-evidence-EvidenceSearchReply-reranked}

```python
reranked: bool = False
```

## `status` \{#agrag-common-data_models-evidence-EvidenceSearchReply-status}

```python
status: EvidenceSearchStatus
```

## `truncated` \{#agrag-common-data_models-evidence-EvidenceSearchReply-truncated}

```python
truncated: bool = False
```

## `unmatched_scope` \{#agrag-common-data_models-evidence-EvidenceSearchReply-unmatched_scope}

```python
unmatched_scope: list[str] = Field(default_factory=list)
```
