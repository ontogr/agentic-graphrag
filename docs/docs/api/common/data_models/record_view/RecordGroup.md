---
title: agrag.common.data_models.record_view.RecordGroup
sidebar_label: RecordGroup
---

# `agrag.common.data_models.record_view.RecordGroup` \{#agrag-common-data_models-record_view-RecordGroup}

Bases: <code>[RecordReply](RecordReply.md)</code>

The rows of one kind of record that a search found.

**Attributes:**

- [**route**](#agrag-common-data_models-record_view-RecordGroup-route) (<code>[DiscoveryRoute](../discovery/DiscoveryRoute.md)</code>) – The kind of record.
- [**searched**](#agrag-common-data_models-record_view-RecordGroup-searched) (<code>bool</code>) – Whether the search for this kind ran. When it is False, no rows say
  nothing about the graph, and the text gives the reason.

## `coverage` \{#agrag-common-data_models-record_view-RecordGroup-coverage}

```python
coverage: EvidenceCoverage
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

## `view_id` \{#agrag-common-data_models-record_view-RecordGroup-view_id}

```python
view_id: str
```
