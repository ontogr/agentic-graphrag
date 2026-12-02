---
title: agrag.common.data_models.owner_readiness.OwnerReadiness
sidebar_label: OwnerReadiness
---

# `agrag.common.data_models.owner_readiness.OwnerReadiness` \{#agrag-common-data_models-owner_readiness-OwnerReadiness}

```python
OwnerReadiness(state:OwnerReadinessState = OwnerReadinessState.STARTING, cause:str | None = None) -> None
```

The current readiness and any terminal failure for one owner.

**Attributes:**

- [**cause**](#agrag-common-data_models-owner_readiness-OwnerReadiness-cause) (<code>str | None</code>) –
- [**state**](#agrag-common-data_models-owner_readiness-OwnerReadiness-state) (<code>[OwnerReadinessState](OwnerReadinessState.md)</code>) –

## `cause` \{#agrag-common-data_models-owner_readiness-OwnerReadiness-cause}

```python
cause: str | None = None
```

## `state` \{#agrag-common-data_models-owner_readiness-OwnerReadiness-state}

```python
state: OwnerReadinessState = OwnerReadinessState.STARTING
```
