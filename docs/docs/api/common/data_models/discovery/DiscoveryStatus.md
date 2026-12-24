---
title: agrag.common.data_models.discovery.DiscoveryStatus
sidebar_label: DiscoveryStatus
---

# `agrag.common.data_models.discovery.DiscoveryStatus` \{#agrag-common-data_models-discovery-DiscoveryStatus}

Bases: <code>StrEnum</code>

The outcome of one list, one route or one lookup.

**Attributes:**

- [**OK**](#agrag-common-data_models-discovery-DiscoveryStatus-OK) – It ran and found something.
- [**EMPTY**](#agrag-common-data_models-discovery-DiscoveryStatus-EMPTY) – It ran and found nothing.
- [**EMPTY_SCOPE**](#agrag-common-data_models-discovery-DiscoveryStatus-EMPTY_SCOPE) – The scope matched no document, so nothing was searched.
- [**UNAVAILABLE**](#agrag-common-data_models-discovery-DiscoveryStatus-UNAVAILABLE) – It cannot run on this graph, or the named entity is not in
  scope. `detail` says which.
- [**PARTIAL**](#agrag-common-data_models-discovery-DiscoveryStatus-PARTIAL) – At least one list failed and at least one did not.
- [**FAILED**](#agrag-common-data_models-discovery-DiscoveryStatus-FAILED) – It was tried and failed.

## `EMPTY` \{#agrag-common-data_models-discovery-DiscoveryStatus-EMPTY}

```python
EMPTY = 'empty'
```

## `EMPTY_SCOPE` \{#agrag-common-data_models-discovery-DiscoveryStatus-EMPTY_SCOPE}

```python
EMPTY_SCOPE = 'empty_scope'
```

## `FAILED` \{#agrag-common-data_models-discovery-DiscoveryStatus-FAILED}

```python
FAILED = 'failed'
```

## `OK` \{#agrag-common-data_models-discovery-DiscoveryStatus-OK}

```python
OK = 'ok'
```

## `PARTIAL` \{#agrag-common-data_models-discovery-DiscoveryStatus-PARTIAL}

```python
PARTIAL = 'partial'
```

## `UNAVAILABLE` \{#agrag-common-data_models-discovery-DiscoveryStatus-UNAVAILABLE}

```python
UNAVAILABLE = 'unavailable'
```
