---
title: agrag.common.data_models.inspection.EntityInspection
sidebar_label: EntityInspection
---

# `agrag.common.data_models.inspection.EntityInspection` \{#agrag-common-data_models-inspection-EntityInspection}

Bases: <code>[Inspection](Inspection-ref.md)\[[InspectedEntity](InspectedEntity.md)\]</code>

One entity. A category that was not requested is None.

**Attributes:**

- [**claims_about**](#agrag-common-data_models-inspection-EntityInspection-claims_about) (<code>[Inventory](Inventory.md)\[[ClaimRecord](../claim/ClaimRecord.md)\] | None</code>) –
- [**claims_held**](#agrag-common-data_models-inspection-EntityInspection-claims_held) (<code>[Inventory](Inventory.md)\[[ClaimRecord](../claim/ClaimRecord.md)\] | None</code>) –
- [**detail**](#agrag-common-data_models-inspection-EntityInspection-detail) (<code>str | None</code>) –
- [**incoming**](#agrag-common-data_models-inspection-EntityInspection-incoming) (<code>[Inventory](Inventory.md)\[[DiscoveredRelation](../discovery/DiscoveredRelation.md)\] | None</code>) –
- [**members**](#agrag-common-data_models-inspection-EntityInspection-members) (<code>[Inventory](Inventory.md)\[[EntityMember](EntityMember.md)\] | None</code>) –
- [**mentions**](#agrag-common-data_models-inspection-EntityInspection-mentions) (<code>[Inventory](Inventory.md)\[[EntityMention](EntityMention.md)\] | None</code>) –
- [**outgoing**](#agrag-common-data_models-inspection-EntityInspection-outgoing) (<code>[Inventory](Inventory.md)\[[DiscoveredRelation](../discovery/DiscoveredRelation.md)\] | None</code>) –
- [**record**](#agrag-common-data_models-inspection-EntityInspection-record) (<code>[RecordT](RecordT.md) | None</code>) –
- [**same_name**](#agrag-common-data_models-inspection-EntityInspection-same_name) (<code>[Inventory](Inventory.md)\[[SameNameEntity](SameNameEntity.md)\] | None</code>) –
- [**status**](#agrag-common-data_models-inspection-EntityInspection-status) (<code>[DiscoveryStatus](../discovery/DiscoveryStatus.md)</code>) –
- [**symmetric**](#agrag-common-data_models-inspection-EntityInspection-symmetric) (<code>[Inventory](Inventory.md)\[[DiscoveredRelation](../discovery/DiscoveredRelation.md)\] | None</code>) –
- [**unmatched_scope**](#agrag-common-data_models-inspection-EntityInspection-unmatched_scope) (<code>list\[str\]</code>) –

## `claims_about` \{#agrag-common-data_models-inspection-EntityInspection-claims_about}

```python
claims_about: Inventory[ClaimRecord] | None = None
```

## `claims_held` \{#agrag-common-data_models-inspection-EntityInspection-claims_held}

```python
claims_held: Inventory[ClaimRecord] | None = None
```

## `detail` \{#agrag-common-data_models-inspection-EntityInspection-detail}

```python
detail: str | None = None
```

## `incoming` \{#agrag-common-data_models-inspection-EntityInspection-incoming}

```python
incoming: Inventory[DiscoveredRelation] | None = None
```

## `members` \{#agrag-common-data_models-inspection-EntityInspection-members}

```python
members: Inventory[EntityMember] | None = None
```

## `mentions` \{#agrag-common-data_models-inspection-EntityInspection-mentions}

```python
mentions: Inventory[EntityMention] | None = None
```

## `outgoing` \{#agrag-common-data_models-inspection-EntityInspection-outgoing}

```python
outgoing: Inventory[DiscoveredRelation] | None = None
```

## `record` \{#agrag-common-data_models-inspection-EntityInspection-record}

```python
record: RecordT | None = None
```

## `same_name` \{#agrag-common-data_models-inspection-EntityInspection-same_name}

```python
same_name: Inventory[SameNameEntity] | None = None
```

## `status` \{#agrag-common-data_models-inspection-EntityInspection-status}

```python
status: DiscoveryStatus
```

## `symmetric` \{#agrag-common-data_models-inspection-EntityInspection-symmetric}

```python
symmetric: Inventory[DiscoveredRelation] | None = None
```

## `unmatched_scope` \{#agrag-common-data_models-inspection-EntityInspection-unmatched_scope}

```python
unmatched_scope: list[str] = Field(default_factory=list)
```
