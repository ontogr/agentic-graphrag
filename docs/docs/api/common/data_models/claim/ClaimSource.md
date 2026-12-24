---
title: agrag.common.data_models.claim.ClaimSource
sidebar_label: ClaimSource
---

# `agrag.common.data_models.claim.ClaimSource` \{#agrag-common-data_models-claim-ClaimSource}

Bases: <code>BaseModel</code>

One fetchable source run of a claim.

**Attributes:**

- [**evidence_id**](#agrag-common-data_models-claim-ClaimSource-evidence_id) (<code>str</code>) – A span id for one contiguous run of cited sentences. When the
  run's offsets cannot be checked against the document text, the id of
  the owning chunk instead.
- [**exact**](#agrag-common-data_models-claim-ClaimSource-exact) (<code>bool</code>) – True for a span id, False for the chunk fallback.

## `evidence_id` \{#agrag-common-data_models-claim-ClaimSource-evidence_id}

```python
evidence_id: str
```

## `exact` \{#agrag-common-data_models-claim-ClaimSource-exact}

```python
exact: bool
```
