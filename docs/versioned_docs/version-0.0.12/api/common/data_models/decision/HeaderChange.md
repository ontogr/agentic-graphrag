---
title: agrag.common.data_models.decision.HeaderChange
sidebar_label: HeaderChange
---

# `agrag.common.data_models.decision.HeaderChange` \{#agrag-common-data_models-decision-HeaderChange}

Bases: <code>BaseModel</code>

One source header value before and after a metadata-only re-ingest.

**Attributes:**

- [**old**](#agrag-common-data_models-decision-HeaderChange-old) (<code>str | None</code>) – The stored value, or None when the header was absent.
- [**new**](#agrag-common-data_models-decision-HeaderChange-new) (<code>str | None</code>) – The incoming value, or None when the header was removed.

## `model_config` \{#agrag-common-data_models-decision-HeaderChange-model_config}

```python
model_config = ConfigDict(frozen=True)
```

## `new` \{#agrag-common-data_models-decision-HeaderChange-new}

```python
new: str | None
```

## `old` \{#agrag-common-data_models-decision-HeaderChange-old}

```python
old: str | None
```
