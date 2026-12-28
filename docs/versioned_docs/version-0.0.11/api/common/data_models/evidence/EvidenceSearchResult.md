---
title: agrag.common.data_models.evidence.EvidenceSearchResult
sidebar_label: EvidenceSearchResult
---

# `agrag.common.data_models.evidence.EvidenceSearchResult` \{#agrag-common-data_models-evidence-EvidenceSearchResult}

Bases: <code>BaseModel</code>

The result of one search call.

**Attributes:**

- [**status**](#agrag-common-data_models-evidence-EvidenceSearchResult-status) (<code>[EvidenceSearchStatus](EvidenceSearchStatus.md)</code>) – The overall outcome. A failed leg never shows as NO_MATCH.
- [**hits**](#agrag-common-data_models-evidence-EvidenceSearchResult-hits) (<code>list\[[EvidenceSearchHit](EvidenceSearchHit.md)\]</code>) – The visible passages, best first. Empty unless status is OK or
  PARTIAL.
- [**has_more**](#agrag-common-data_models-evidence-EvidenceSearchResult-has_more) (<code>bool</code>) – True when the search found visible passages that rank after
  these hits. False does not show that no other passage matches. Read
  `coverage` for that.
- [**next_cursor**](#agrag-common-data_models-evidence-EvidenceSearchResult-next_cursor) (<code>str | None</code>) – Continues directly after the last hit when passed to the
  same search. Set exactly when `has_more` is True.
- [**coverage**](#agrag-common-data_models-evidence-EvidenceSearchResult-coverage) (<code>[EvidenceCoverage](EvidenceCoverage.md)</code>) – How far the candidates of the indexes were read.
- [**truncated**](#agrag-common-data_models-evidence-EvidenceSearchResult-truncated) (<code>bool</code>) – True when the search reached its candidate ceiling before it
  found `limit` visible passages, or when a serving layer capped the
  limit or dropped hits to meet a size limit.
- [**index_state**](#agrag-common-data_models-evidence-EvidenceSearchResult-index_state) (<code>[IndexState](IndexState.md) | None</code>) – Whether the needed indexes were ready. None when no index
  was checked, which happens for an empty scope.
- [**failures**](#agrag-common-data_models-evidence-EvidenceSearchResult-failures) (<code>list\[[LegFailure](LegFailure.md)\]</code>) – Failed legs, a failed rerank stage and a failed run status
  read. A failed rerank or run status read does not change the status.
- [**reranked**](#agrag-common-data_models-evidence-EvidenceSearchResult-reranked) (<code>bool</code>) – True when a reranker reordered the hits. Each hit's score is
  then the cross-encoder score, whose scale differs from the fused
  score.
- [**unmatched_scope**](#agrag-common-data_models-evidence-EvidenceSearchResult-unmatched_scope) (<code>list\[str\]</code>) – Scope keys and prefixes that matched no stored
  document. It explains an empty result that is caused by a wrong key.

## `coverage` \{#agrag-common-data_models-evidence-EvidenceSearchResult-coverage}

```python
coverage: EvidenceCoverage = EvidenceCoverage.UNKNOWN
```

## `failures` \{#agrag-common-data_models-evidence-EvidenceSearchResult-failures}

```python
failures: list[LegFailure] = Field(default_factory=list)
```

## `has_more` \{#agrag-common-data_models-evidence-EvidenceSearchResult-has_more}

```python
has_more: bool = False
```

## `hits` \{#agrag-common-data_models-evidence-EvidenceSearchResult-hits}

```python
hits: list[EvidenceSearchHit] = Field(default_factory=list)
```

## `index_state` \{#agrag-common-data_models-evidence-EvidenceSearchResult-index_state}

```python
index_state: IndexState | None = None
```

## `next_cursor` \{#agrag-common-data_models-evidence-EvidenceSearchResult-next_cursor}

```python
next_cursor: str | None = None
```

## `reranked` \{#agrag-common-data_models-evidence-EvidenceSearchResult-reranked}

```python
reranked: bool = False
```

## `status` \{#agrag-common-data_models-evidence-EvidenceSearchResult-status}

```python
status: EvidenceSearchStatus
```

## `truncated` \{#agrag-common-data_models-evidence-EvidenceSearchResult-truncated}

```python
truncated: bool = False
```

## `unmatched_scope` \{#agrag-common-data_models-evidence-EvidenceSearchResult-unmatched_scope}

```python
unmatched_scope: list[str] = Field(default_factory=list)
```
