---
title: agrag.common.data_models.inspection.Inventory
sidebar_label: Inventory
---

# `agrag.common.data_models.inspection.Inventory` \{#agrag-common-data_models-inspection-Inventory}

Bases: <code>BaseModel</code>, <code>Generic\[[RecordT](RecordT.md)\]</code>

The records of one category, all of them unless the call set a limit.

**Attributes:**

- [**status**](#agrag-common-data_models-inspection-Inventory-status) (<code>[DiscoveryStatus](../discovery/DiscoveryStatus.md)</code>) – `ok`, `empty` or `failed`. A failure leaves the other categories
  as they are. A linked record that is not visible is left out without a
  sign, like one that does not exist.
- [**records**](#agrag-common-data_models-inspection-Inventory-records) (<code>list\[[RecordT](RecordT.md)\]</code>) – The records, in a fixed order.
- [**total**](#agrag-common-data_models-inspection-Inventory-total) (<code>int</code>) – The number of records in the whole category.
- [**next_cursor**](#agrag-common-data_models-inspection-Inventory-next_cursor) (<code>str | None</code>) – Continues after these records, or None when none follow.
- [**detail**](#agrag-common-data_models-inspection-Inventory-detail) (<code>str | None</code>) – What is missing or went wrong, or None.

## `detail` \{#agrag-common-data_models-inspection-Inventory-detail}

```python
detail: str | None = None
```

## `next_cursor` \{#agrag-common-data_models-inspection-Inventory-next_cursor}

```python
next_cursor: str | None = None
```

## `records` \{#agrag-common-data_models-inspection-Inventory-records}

```python
records: list[RecordT] = Field(default_factory=list)
```

## `status` \{#agrag-common-data_models-inspection-Inventory-status}

```python
status: DiscoveryStatus
```

## `total` \{#agrag-common-data_models-inspection-Inventory-total}

```python
total: int = 0
```
