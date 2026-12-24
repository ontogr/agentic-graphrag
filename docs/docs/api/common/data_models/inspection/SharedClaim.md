---
title: agrag.common.data_models.inspection.SharedClaim
sidebar_label: SharedClaim
---

# `agrag.common.data_models.inspection.SharedClaim` \{#agrag-common-data_models-inspection-SharedClaim}

Bases: <code>BaseModel</code>

A lead: another claim about one of the same participants.

**Attributes:**

- [**claim**](#agrag-common-data_models-inspection-SharedClaim-claim) (<code>[ClaimRecord](../claim/ClaimRecord.md)</code>) – The other claim.
- [**shared_entity_ids**](#agrag-common-data_models-inspection-SharedClaim-shared_entity_ids) (<code>list\[str\]</code>) – The participants that both claims are about. Nothing
  else is known to join them.

## `claim` \{#agrag-common-data_models-inspection-SharedClaim-claim}

```python
claim: ClaimRecord
```

## `shared_entity_ids` \{#agrag-common-data_models-inspection-SharedClaim-shared_entity_ids}

```python
shared_entity_ids: list[str]
```
