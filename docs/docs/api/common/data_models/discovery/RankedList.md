---
title: agrag.common.data_models.discovery.RankedList
sidebar_label: RankedList
---

# `agrag.common.data_models.discovery.RankedList` \{#agrag-common-data_models-discovery-RankedList}

Bases: <code>BaseModel</code>, <code>Generic\[[RecordT](RecordT.md)\]</code>

The hits of one method over one view of the records.

**Attributes:**

- [**view**](#agrag-common-data_models-discovery-RankedList-view) (<code>str</code>) – The text of the records that was compared with the query.
- [**method**](#agrag-common-data_models-discovery-RankedList-method) (<code>Literal['exact', 'lexical', 'semantic']</code>) – How it was compared.
- [**status**](#agrag-common-data_models-discovery-RankedList-status) (<code>[DiscoveryStatus](DiscoveryStatus.md)</code>) – The outcome of this list alone.
- [**searched**](#agrag-common-data_models-discovery-RankedList-searched) (<code>int</code>) – The records that have this view and were all compared.
- [**matched**](#agrag-common-data_models-discovery-RankedList-matched) (<code>int</code>) – The records that matched, before `limit` was applied.
- [**hits**](#agrag-common-data_models-discovery-RankedList-hits) (<code>list\[[DiscoveryHit](DiscoveryHit.md)\[[RecordT](RecordT.md)\]\]</code>) – The best matches, equal scores ordered by kind of match, then id.
- [**next_cursor**](#agrag-common-data_models-discovery-RankedList-next_cursor) (<code>str | None</code>) – Continues this list after its last hit, or None when no match
  follows.
- [**detail**](#agrag-common-data_models-discovery-RankedList-detail) (<code>str | None</code>) – What went wrong, or None.
- [**unavailable**](#agrag-common-data_models-discovery-RankedList-unavailable) (<code>str | None</code>) – The message of the embedder when it could not answer, or None.

## `detail` \{#agrag-common-data_models-discovery-RankedList-detail}

```python
detail: str | None = None
```

## `hits` \{#agrag-common-data_models-discovery-RankedList-hits}

```python
hits: list[DiscoveryHit[RecordT]] = Field(default_factory=list)
```

## `matched` \{#agrag-common-data_models-discovery-RankedList-matched}

```python
matched: int = 0
```

## `method` \{#agrag-common-data_models-discovery-RankedList-method}

```python
method: Literal['exact', 'lexical', 'semantic']
```

## `next_cursor` \{#agrag-common-data_models-discovery-RankedList-next_cursor}

```python
next_cursor: str | None = None
```

## `searched` \{#agrag-common-data_models-discovery-RankedList-searched}

```python
searched: int = 0
```

## `status` \{#agrag-common-data_models-discovery-RankedList-status}

```python
status: DiscoveryStatus
```

## `unavailable` \{#agrag-common-data_models-discovery-RankedList-unavailable}

```python
unavailable: str | None = None
```

## `view` \{#agrag-common-data_models-discovery-RankedList-view}

```python
view: str
```
