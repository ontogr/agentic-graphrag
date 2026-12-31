---
title: agrag.common.data_models.expansion.Expansion
sidebar_label: Expansion
---

# `agrag.common.data_models.expansion.Expansion` \{#agrag-common-data_models-expansion-Expansion}

Bases: <code>[Inspection](../inspection/Inspection-ref.md)\[[RecordRef](RecordRef.md)\]</code>

The immediate connections of one record, one complete list for each kind.

A kind that was not requested, or that the record cannot have, is None. A kind is
`unavailable` when the passage is not current, because only current passages
state anything.

**Attributes:**

- [**assertion**](#agrag-common-data_models-expansion-Expansion-assertion) (<code>[Inventory](../inspection/Inventory.md)\[[Connection](Connection.md)\] | None</code>) –
- [**claim**](#agrag-common-data_models-expansion-Expansion-claim) (<code>[Inventory](../inspection/Inventory.md)\[[Connection](Connection.md)\] | None</code>) –
- [**detail**](#agrag-common-data_models-expansion-Expansion-detail) (<code>str | None</code>) –
- [**document**](#agrag-common-data_models-expansion-Expansion-document) (<code>[Inventory](../inspection/Inventory.md)\[[Connection](Connection.md)\] | None</code>) –
- [**endpoint**](#agrag-common-data_models-expansion-Expansion-endpoint) (<code>[Inventory](../inspection/Inventory.md)\[[Connection](Connection.md)\] | None</code>) –
- [**holder**](#agrag-common-data_models-expansion-Expansion-holder) (<code>[Inventory](../inspection/Inventory.md)\[[Connection](Connection.md)\] | None</code>) –
- [**member**](#agrag-common-data_models-expansion-Expansion-member) (<code>[Inventory](../inspection/Inventory.md)\[[Connection](Connection.md)\] | None</code>) –
- [**mention**](#agrag-common-data_models-expansion-Expansion-mention) (<code>[Inventory](../inspection/Inventory.md)\[[Connection](Connection.md)\] | None</code>) –
- [**next**](#agrag-common-data_models-expansion-Expansion-next) (<code>[Inventory](../inspection/Inventory.md)\[[Connection](Connection.md)\] | None</code>) –
- [**participant**](#agrag-common-data_models-expansion-Expansion-participant) (<code>[Inventory](../inspection/Inventory.md)\[[Connection](Connection.md)\] | None</code>) –
- [**previous**](#agrag-common-data_models-expansion-Expansion-previous) (<code>[Inventory](../inspection/Inventory.md)\[[Connection](Connection.md)\] | None</code>) –
- [**record**](#agrag-common-data_models-expansion-Expansion-record) (<code>[RecordT](../inspection/RecordT.md) | None</code>) –
- [**status**](#agrag-common-data_models-expansion-Expansion-status) (<code>[DiscoveryStatus](../discovery/DiscoveryStatus.md)</code>) –
- [**support**](#agrag-common-data_models-expansion-Expansion-support) (<code>[Inventory](../inspection/Inventory.md)\[[Connection](Connection.md)\] | None</code>) –
- [**unmatched_scope**](#agrag-common-data_models-expansion-Expansion-unmatched_scope) (<code>list\[str\]</code>) –

## `assertion` \{#agrag-common-data_models-expansion-Expansion-assertion}

```python
assertion: Inventory[Connection] | None = None
```

## `claim` \{#agrag-common-data_models-expansion-Expansion-claim}

```python
claim: Inventory[Connection] | None = None
```

## `detail` \{#agrag-common-data_models-expansion-Expansion-detail}

```python
detail: str | None = None
```

## `document` \{#agrag-common-data_models-expansion-Expansion-document}

```python
document: Inventory[Connection] | None = None
```

## `endpoint` \{#agrag-common-data_models-expansion-Expansion-endpoint}

```python
endpoint: Inventory[Connection] | None = None
```

## `holder` \{#agrag-common-data_models-expansion-Expansion-holder}

```python
holder: Inventory[Connection] | None = None
```

## `member` \{#agrag-common-data_models-expansion-Expansion-member}

```python
member: Inventory[Connection] | None = None
```

## `mention` \{#agrag-common-data_models-expansion-Expansion-mention}

```python
mention: Inventory[Connection] | None = None
```

## `next` \{#agrag-common-data_models-expansion-Expansion-next}

```python
next: Inventory[Connection] | None = None
```

## `participant` \{#agrag-common-data_models-expansion-Expansion-participant}

```python
participant: Inventory[Connection] | None = None
```

## `previous` \{#agrag-common-data_models-expansion-Expansion-previous}

```python
previous: Inventory[Connection] | None = None
```

## `record` \{#agrag-common-data_models-expansion-Expansion-record}

```python
record: RecordT | None = None
```

## `status` \{#agrag-common-data_models-expansion-Expansion-status}

```python
status: DiscoveryStatus
```

## `support` \{#agrag-common-data_models-expansion-Expansion-support}

```python
support: Inventory[Connection] | None = None
```

## `unmatched_scope` \{#agrag-common-data_models-expansion-Expansion-unmatched_scope}

```python
unmatched_scope: list[str] = Field(default_factory=list)
```
