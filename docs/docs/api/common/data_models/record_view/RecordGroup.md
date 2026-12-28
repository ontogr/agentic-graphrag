---
title: agrag.common.data_models.record_view.RecordGroup
sidebar_label: RecordGroup
---

# `agrag.common.data_models.record_view.RecordGroup` \{#agrag-common-data_models-record_view-RecordGroup}

Bases: <code>[RecordReply](RecordReply.md)</code>

The rows of one kind of record that a search found.

**Attributes:**

- [**route**](#agrag-common-data_models-record_view-RecordGroup-route) (<code>[DiscoveryRoute](../discovery/DiscoveryRoute.md)</code>) – The kind of record.
- [**searched**](#agrag-common-data_models-record_view-RecordGroup-searched) (<code>bool</code>) – Whether the search for this kind ran. When it is False, an empty
  group says nothing about the graph, and the text gives the reason.
- [**total**](#agrag-common-data_models-record_view-RecordGroup-total) (<code>int</code>) – For entities, relationships and claims, all that were ranked. For
  passages, the rows that this page of the passage search returned, because
  the search does not count all matches.
- [**unavailable**](#agrag-common-data_models-record_view-RecordGroup-unavailable) (<code>str | None</code>) – The message of the embedder when it could not answer this
  search, or None.
- [**hits_complete**](#agrag-common-data_models-record_view-RecordGroup-hits_complete) (<code>bool</code>) – Whether every hit of the search is in the group, even when a
  part of the search failed.

## `coverage` \{#agrag-common-data_models-record_view-RecordGroup-coverage}

```python
coverage: EvidenceCoverage
```

## `hits_complete` \{#agrag-common-data_models-record_view-RecordGroup-hits_complete}

```python
hits_complete: bool = False
```

## `items` \{#agrag-common-data_models-record_view-RecordGroup-items}

```python
items: list[ReplyItem] = Field(default_factory=list)
```

## `next_cursor` \{#agrag-common-data_models-record_view-RecordGroup-next_cursor}

```python
next_cursor: str | None = None
```

## `route` \{#agrag-common-data_models-record_view-RecordGroup-route}

```python
route: DiscoveryRoute
```

## `searched` \{#agrag-common-data_models-record_view-RecordGroup-searched}

```python
searched: bool
```

## `text` \{#agrag-common-data_models-record_view-RecordGroup-text}

```python
text: str
```

## `total` \{#agrag-common-data_models-record_view-RecordGroup-total}

```python
total: int
```

## `unavailable` \{#agrag-common-data_models-record_view-RecordGroup-unavailable}

```python
unavailable: str | None = None
```

## `view_id` \{#agrag-common-data_models-record_view-RecordGroup-view_id}

```python
view_id: str
```
