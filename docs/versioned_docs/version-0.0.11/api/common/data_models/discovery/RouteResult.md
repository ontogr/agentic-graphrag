---
title: agrag.common.data_models.discovery.RouteResult
sidebar_label: RouteResult
---

# `agrag.common.data_models.discovery.RouteResult` \{#agrag-common-data_models-discovery-RouteResult}

Bases: <code>BaseModel</code>, <code>Generic\[[RecordT](RecordT.md)\]</code>

Every ranked list of one route.

**Attributes:**

- [**status**](#agrag-common-data_models-discovery-RouteResult-status) (<code>[DiscoveryStatus](DiscoveryStatus.md)</code>) – The outcome of the route.
- [**eligible**](#agrag-common-data_models-discovery-RouteResult-eligible) (<code>int</code>) – The visible records in scope.
- [**lists**](#agrag-common-data_models-discovery-RouteResult-lists) (<code>list\[[RankedList](RankedList.md)\[[RecordT](RecordT.md)\]\]</code>) – One list for each view and method.
- [**unmatched_scope**](#agrag-common-data_models-discovery-RouteResult-unmatched_scope) (<code>list\[str\]</code>) – Scope entries that matched no stored document.
- [**detail**](#agrag-common-data_models-discovery-RouteResult-detail) (<code>str | None</code>) – Why the route did not run, or None.

## `detail` \{#agrag-common-data_models-discovery-RouteResult-detail}

```python
detail: str | None = None
```

## `eligible` \{#agrag-common-data_models-discovery-RouteResult-eligible}

```python
eligible: int = 0
```

## `lists` \{#agrag-common-data_models-discovery-RouteResult-lists}

```python
lists: list[RankedList[RecordT]] = Field(default_factory=list)
```

## `status` \{#agrag-common-data_models-discovery-RouteResult-status}

```python
status: DiscoveryStatus
```

## `unmatched_scope` \{#agrag-common-data_models-discovery-RouteResult-unmatched_scope}

```python
unmatched_scope: list[str] = Field(default_factory=list)
```
