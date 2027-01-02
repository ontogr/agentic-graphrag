---
title: agrag.common.data_models.client_enrichment.ItemOutcome
sidebar_label: ItemOutcome
---

# `agrag.common.data_models.client_enrichment.ItemOutcome` \{#agrag-common-data_models-client_enrichment-ItemOutcome}

Bases: <code>TypedDict</code>

The durable result of applying one client work result.

The `failures` key is set for community reports. It lists the steps after
the saved result that failed, such as the external vector copy.

**Attributes:**

- [**error**](#agrag-common-data_models-client_enrichment-ItemOutcome-error) (<code>str</code>) –
- [**failures**](#agrag-common-data_models-client_enrichment-ItemOutcome-failures) (<code>NotRequired\[list\[[StageFailure](../stage_failure/StageFailure.md)\]\]</code>) –
- [**item_id**](#agrag-common-data_models-client_enrichment-ItemOutcome-item_id) (<code>str</code>) –
- [**status**](#agrag-common-data_models-client_enrichment-ItemOutcome-status) (<code>[ItemStatus](ItemStatus.md)</code>) –

## `error` \{#agrag-common-data_models-client_enrichment-ItemOutcome-error}

```python
error: str
```

## `failures` \{#agrag-common-data_models-client_enrichment-ItemOutcome-failures}

```python
failures: NotRequired[list[StageFailure]]
```

## `item_id` \{#agrag-common-data_models-client_enrichment-ItemOutcome-item_id}

```python
item_id: str
```

## `status` \{#agrag-common-data_models-client_enrichment-ItemOutcome-status}

```python
status: ItemStatus
```
