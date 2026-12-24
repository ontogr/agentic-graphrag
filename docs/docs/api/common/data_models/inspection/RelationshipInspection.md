---
title: agrag.common.data_models.inspection.RelationshipInspection
sidebar_label: RelationshipInspection
---

# `agrag.common.data_models.inspection.RelationshipInspection` \{#agrag-common-data_models-inspection-RelationshipInspection}

Bases: <code>[Inspection](Inspection-ref.md)\[[DiscoveredRelation](../discovery/DiscoveredRelation.md)\]</code>

One stated relation with every quote. Categories not requested are None.

**Attributes:**

- [**claims**](#agrag-common-data_models-inspection-RelationshipInspection-claims) (<code>[Inventory](Inventory.md)\[[QuotedClaim](QuotedClaim.md)\] | None</code>) –
- [**detail**](#agrag-common-data_models-inspection-RelationshipInspection-detail) (<code>str | None</code>) –
- [**parallel**](#agrag-common-data_models-inspection-RelationshipInspection-parallel) (<code>[Inventory](Inventory.md)\[[DiscoveredRelation](../discovery/DiscoveredRelation.md)\] | None</code>) –
- [**record**](#agrag-common-data_models-inspection-RelationshipInspection-record) (<code>[RecordT](RecordT.md) | None</code>) –
- [**status**](#agrag-common-data_models-inspection-RelationshipInspection-status) (<code>[DiscoveryStatus](../discovery/DiscoveryStatus.md)</code>) –
- [**unmatched_scope**](#agrag-common-data_models-inspection-RelationshipInspection-unmatched_scope) (<code>list\[str\]</code>) –

## `claims` \{#agrag-common-data_models-inspection-RelationshipInspection-claims}

```python
claims: Inventory[QuotedClaim] | None = None
```

## `detail` \{#agrag-common-data_models-inspection-RelationshipInspection-detail}

```python
detail: str | None = None
```

## `parallel` \{#agrag-common-data_models-inspection-RelationshipInspection-parallel}

```python
parallel: Inventory[DiscoveredRelation] | None = None
```

## `record` \{#agrag-common-data_models-inspection-RelationshipInspection-record}

```python
record: RecordT | None = None
```

## `status` \{#agrag-common-data_models-inspection-RelationshipInspection-status}

```python
status: DiscoveryStatus
```

## `unmatched_scope` \{#agrag-common-data_models-inspection-RelationshipInspection-unmatched_scope}

```python
unmatched_scope: list[str] = Field(default_factory=list)
```
