---
title: agrag.common.data_models.discovery
sidebar_label: discovery
---

# `agrag.common.data_models.discovery` \{#agrag-common-data_models-discovery}

Models for discovery of entities, relations, claims and passages.

Each route returns its own ranked lists. A score only orders the hits of its own
list. Scores of two lists are not on one scale and are never combined here.

**Classes:**

- [**DiscoveredEntity**](DiscoveredEntity.md) – One matched entity group.
- [**DiscoveredRelation**](DiscoveredRelation.md) – One stored relation that a current passage in scope states.
- [**DiscoveryHit**](DiscoveryHit.md) – One hit of one ranked list.
- [**DiscoveryResult**](DiscoveryResult.md) – The separate results of the requested routes. A route not asked for is None.
- [**DiscoveryRoute**](DiscoveryRoute.md) – What a route finds.
- [**DiscoveryStatus**](DiscoveryStatus.md) – The outcome of one list, one route or one lookup.
- [**PassageRoute**](PassageRoute.md) – The unchanged passage search.
- [**RankedList**](RankedList.md) – The hits of one method over one view of the records.
- [**RelationEndpoint**](RelationEndpoint.md) – One end of a stored relation.
- [**RelationLookup**](RelationLookup.md) – The stored relations that fit given ends, types or ids. They are not ranked.
- [**RelationSupport**](RelationSupport.md) – A current passage that states a relation.
- [**RouteResult**](RouteResult.md) – Every ranked list of one route.

**Attributes:**

- [**RecordT**](RecordT.md) –
