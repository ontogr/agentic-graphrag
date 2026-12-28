---
title: agrag.common.data_models.navigation.NavigationResult
sidebar_label: NavigationResult
---

# `agrag.common.data_models.navigation.NavigationResult` \{#agrag-common-data_models-navigation-NavigationResult}

Bases: <code>BaseModel</code>

The result of one navigation call.

**Attributes:**

- [**status**](#agrag-common-data_models-navigation-NavigationResult-status) (<code>[NavigationStatus](NavigationStatus.md)</code>) – The overall outcome.
- [**item**](#agrag-common-data_models-navigation-NavigationResult-item) (<code>[NavigationItem](NavigationItem.md) | None</code>) – The neighboring passage, or None when there is none.
- [**version_status**](#agrag-common-data_models-navigation-NavigationResult-version_status) (<code>[VersionStatus](../evidence/VersionStatus.md) | None</code>) – Whether the starting passage comes from the latest ingest.
  None when no passage was resolved.
- [**detail**](#agrag-common-data_models-navigation-NavigationResult-detail) (<code>str | None</code>) – A short message for a malformed or failed id. None otherwise.

## `detail` \{#agrag-common-data_models-navigation-NavigationResult-detail}

```python
detail: str | None = None
```

## `item` \{#agrag-common-data_models-navigation-NavigationResult-item}

```python
item: NavigationItem | None = None
```

## `status` \{#agrag-common-data_models-navigation-NavigationResult-status}

```python
status: NavigationStatus
```

## `version_status` \{#agrag-common-data_models-navigation-NavigationResult-version_status}

```python
version_status: VersionStatus | None = None
```
