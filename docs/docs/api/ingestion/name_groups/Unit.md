---
title: agrag.ingestion.name_groups.Unit
sidebar_label: Unit
---

# `agrag.ingestion.name_groups.Unit` \{#agrag-ingestion-name_groups-Unit}

```python
Unit(anchor:UUID, mention_ids:list[UUID], member_ids:list[UUID], names:set[str]) -> None
```

What one number of a question stands for.

**Attributes:**

- [**anchor**](#agrag-ingestion-name_groups-Unit-anchor) (<code>UUID</code>) – The entity whose name and passage the card shows.
- [**mention_ids**](#agrag-ingestion-name_groups-Unit-mention_ids) (<code>list\[UUID\]</code>) – The unit's mentions of the anchor's name.
- [**member_ids**](#agrag-ingestion-name_groups-Unit-member_ids) (<code>list\[UUID\]</code>) – Every entity of the unit, other names included.
- [**names**](#agrag-ingestion-name_groups-Unit-names) (<code>set\[str\]</code>) – The names of the unit's entities.

## `anchor` \{#agrag-ingestion-name_groups-Unit-anchor}

```python
anchor: UUID
```

## `member_ids` \{#agrag-ingestion-name_groups-Unit-member_ids}

```python
member_ids: list[UUID]
```

## `mention_ids` \{#agrag-ingestion-name_groups-Unit-mention_ids}

```python
mention_ids: list[UUID]
```

## `names` \{#agrag-ingestion-name_groups-Unit-names}

```python
names: set[str]
```
