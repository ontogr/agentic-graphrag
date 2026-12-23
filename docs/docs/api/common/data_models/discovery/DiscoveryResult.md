---
title: agrag.common.data_models.discovery.DiscoveryResult
sidebar_label: DiscoveryResult
---

# `agrag.common.data_models.discovery.DiscoveryResult` \{#agrag-common-data_models-discovery-DiscoveryResult}

Bases: <code>BaseModel</code>

The separate results of the requested routes. A route not asked for is None.

**Attributes:**

- [**query**](#agrag-common-data_models-discovery-DiscoveryResult-query) (<code>str</code>) – The question, unchanged.
- [**scope**](#agrag-common-data_models-discovery-DiscoveryResult-scope) (<code>list\[str\]</code>) – The document scope that every route applied.
- [**entities**](#agrag-common-data_models-discovery-DiscoveryResult-entities) (<code>[RouteResult](RouteResult.md)\[[DiscoveredEntity](DiscoveredEntity.md)\] | None</code>) – Entities found by exact name, words and meaning.
- [**relations**](#agrag-common-data_models-discovery-DiscoveryResult-relations) (<code>[RouteResult](RouteResult.md)\[[DiscoveredRelation](DiscoveredRelation.md)\] | None</code>) – Stored relations found by words and meaning, for each view.
- [**claims**](#agrag-common-data_models-discovery-DiscoveryResult-claims) (<code>[RouteResult](RouteResult.md)\[[ClaimRecord](../claim/ClaimRecord.md)\] | None</code>) – Claims found by words and meaning.
- [**passages**](#agrag-common-data_models-discovery-DiscoveryResult-passages) (<code>[PassageRoute](PassageRoute.md) | None</code>) – Passages from the existing passage search.

## `claims` \{#agrag-common-data_models-discovery-DiscoveryResult-claims}

```python
claims: RouteResult[ClaimRecord] | None = None
```

## `entities` \{#agrag-common-data_models-discovery-DiscoveryResult-entities}

```python
entities: RouteResult[DiscoveredEntity] | None = None
```

## `passages` \{#agrag-common-data_models-discovery-DiscoveryResult-passages}

```python
passages: PassageRoute | None = None
```

## `query` \{#agrag-common-data_models-discovery-DiscoveryResult-query}

```python
query: str
```

## `relations` \{#agrag-common-data_models-discovery-DiscoveryResult-relations}

```python
relations: RouteResult[DiscoveredRelation] | None = None
```

## `scope` \{#agrag-common-data_models-discovery-DiscoveryResult-scope}

```python
scope: list[str]
```
