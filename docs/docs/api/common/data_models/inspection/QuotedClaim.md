---
title: agrag.common.data_models.inspection.QuotedClaim
sidebar_label: QuotedClaim
---

# `agrag.common.data_models.inspection.QuotedClaim` \{#agrag-common-data_models-inspection-QuotedClaim}

Bases: <code>BaseModel</code>

A claim that cites words which a relation quotes.

The basis is the shared words. It does not say that the claim supports or
denies the relation.

**Attributes:**

- [**claim**](#agrag-common-data_models-inspection-QuotedClaim-claim) (<code>[ClaimRecord](../claim/ClaimRecord.md)</code>) – The claim.
- [**end_ids**](#agrag-common-data_models-inspection-QuotedClaim-end_ids) (<code>list\[str\]</code>) – The ends of the relation that the claim links.
- [**source_ids**](#agrag-common-data_models-inspection-QuotedClaim-source_ids) (<code>list\[str\]</code>) – The claim's sources that overlap a quote of the relation.

## `claim` \{#agrag-common-data_models-inspection-QuotedClaim-claim}

```python
claim: ClaimRecord
```

## `end_ids` \{#agrag-common-data_models-inspection-QuotedClaim-end_ids}

```python
end_ids: list[str]
```

## `source_ids` \{#agrag-common-data_models-inspection-QuotedClaim-source_ids}

```python
source_ids: list[str]
```
