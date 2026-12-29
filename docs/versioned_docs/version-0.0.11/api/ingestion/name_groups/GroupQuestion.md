---
title: agrag.ingestion.name_groups.GroupQuestion
sidebar_label: GroupQuestion
---

# `agrag.ingestion.name_groups.GroupQuestion` \{#agrag-ingestion-name_groups-GroupQuestion}

```python
GroupQuestion(item_id:str, label:str, units:list[Unit], different:list[list[int]], pairs:list[OpenPair]) -> None
```

Numbered units to sort into things.

**Attributes:**

- [**item_id**](#agrag-ingestion-name_groups-GroupQuestion-item_id) (<code>str</code>) – The id a client answers under.
- [**label**](#agrag-ingestion-name_groups-GroupQuestion-label) (<code>str</code>) – The entity type of all units.
- [**units**](#agrag-ingestion-name_groups-GroupQuestion-units) (<code>list\[[Unit](Unit.md)\]</code>) – The numbered units, in order.
- [**different**](#agrag-ingestion-name_groups-GroupQuestion-different) (<code>list\[list\[int\]\]</code>) – Pairs of unit numbers that a block already keeps apart.
- [**pairs**](#agrag-ingestion-name_groups-GroupQuestion-pairs) (<code>list\[[OpenPair](OpenPair.md)\]</code>) – The open pairs that an answer closes. Empty for equal names.

## `different` \{#agrag-ingestion-name_groups-GroupQuestion-different}

```python
different: list[list[int]]
```

## `item_id` \{#agrag-ingestion-name_groups-GroupQuestion-item_id}

```python
item_id: str
```

## `keeps_apart` \{#agrag-ingestion-name_groups-GroupQuestion-keeps_apart}

```python
keeps_apart: bool
```

Whether different groups of the answer are kept apart.

## `label` \{#agrag-ingestion-name_groups-GroupQuestion-label}

```python
label: str
```

## `pairs` \{#agrag-ingestion-name_groups-GroupQuestion-pairs}

```python
pairs: list[OpenPair]
```

## `units` \{#agrag-ingestion-name_groups-GroupQuestion-units}

```python
units: list[Unit]
```
