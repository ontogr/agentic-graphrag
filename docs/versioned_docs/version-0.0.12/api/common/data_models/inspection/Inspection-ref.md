---
title: agrag.common.data_models.inspection.Inspection
sidebar_label: Inspection
---

# `agrag.common.data_models.inspection.Inspection` \{#agrag-common-data_models-inspection-Inspection}

Bases: <code>BaseModel</code>, <code>Generic\[[RecordT](RecordT.md)\]</code>

The outcome of one inspection.

**Attributes:**

- [**status**](#agrag-common-data_models-inspection-Inspection-status) (<code>[DiscoveryStatus](../discovery/DiscoveryStatus.md)</code>) – `ok`, `partial` when a category failed,
  `empty_scope` when the scope matches no document, `unavailable`, or
  `failed`. A missing record and one outside the scope are both
  `unavailable`, with the same detail.
- [**record**](#agrag-common-data_models-inspection-Inspection-record) (<code>[RecordT](RecordT.md) | None</code>) – What was inspected, or None.
- [**unmatched_scope**](#agrag-common-data_models-inspection-Inspection-unmatched_scope) (<code>list\[str\]</code>) – Scope entries that matched no stored document.
- [**detail**](#agrag-common-data_models-inspection-Inspection-detail) (<code>str | None</code>) – Why there is no record, or None.

## `detail` \{#agrag-common-data_models-inspection-Inspection-detail}

```python
detail: str | None = None
```

## `record` \{#agrag-common-data_models-inspection-Inspection-record}

```python
record: RecordT | None = None
```

## `status` \{#agrag-common-data_models-inspection-Inspection-status}

```python
status: DiscoveryStatus
```

## `unmatched_scope` \{#agrag-common-data_models-inspection-Inspection-unmatched_scope}

```python
unmatched_scope: list[str] = Field(default_factory=list)
```
