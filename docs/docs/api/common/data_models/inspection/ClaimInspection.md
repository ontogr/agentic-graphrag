---
title: agrag.common.data_models.inspection.ClaimInspection
sidebar_label: ClaimInspection
---

# `agrag.common.data_models.inspection.ClaimInspection` \{#agrag-common-data_models-inspection-ClaimInspection}

Bases: <code>[Inspection](Inspection-ref.md)\[[InspectedClaim](InspectedClaim.md)\]</code>

One claim with its cited sentences. Categories not requested are None.

**Attributes:**

- [**detail**](#agrag-common-data_models-inspection-ClaimInspection-detail) (<code>str | None</code>) –
- [**participants**](#agrag-common-data_models-inspection-ClaimInspection-participants) (<code>[Inventory](Inventory.md)\[[ClaimParticipant](../claim/ClaimParticipant.md)\] | None</code>) –
- [**record**](#agrag-common-data_models-inspection-ClaimInspection-record) (<code>[RecordT](RecordT.md) | None</code>) –
- [**shared**](#agrag-common-data_models-inspection-ClaimInspection-shared) (<code>[Inventory](Inventory.md)\[[SharedClaim](SharedClaim.md)\] | None</code>) –
- [**status**](#agrag-common-data_models-inspection-ClaimInspection-status) (<code>[DiscoveryStatus](../discovery/DiscoveryStatus.md)</code>) –
- [**unmatched_scope**](#agrag-common-data_models-inspection-ClaimInspection-unmatched_scope) (<code>list\[str\]</code>) –

## `detail` \{#agrag-common-data_models-inspection-ClaimInspection-detail}

```python
detail: str | None = None
```

## `participants` \{#agrag-common-data_models-inspection-ClaimInspection-participants}

```python
participants: Inventory[ClaimParticipant] | None = None
```

## `record` \{#agrag-common-data_models-inspection-ClaimInspection-record}

```python
record: RecordT | None = None
```

## `shared` \{#agrag-common-data_models-inspection-ClaimInspection-shared}

```python
shared: Inventory[SharedClaim] | None = None
```

## `status` \{#agrag-common-data_models-inspection-ClaimInspection-status}

```python
status: DiscoveryStatus
```

## `unmatched_scope` \{#agrag-common-data_models-inspection-ClaimInspection-unmatched_scope}

```python
unmatched_scope: list[str] = Field(default_factory=list)
```
