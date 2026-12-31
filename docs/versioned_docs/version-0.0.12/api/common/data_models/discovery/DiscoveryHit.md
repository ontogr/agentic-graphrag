---
title: agrag.common.data_models.discovery.DiscoveryHit
sidebar_label: DiscoveryHit
---

# `agrag.common.data_models.discovery.DiscoveryHit` \{#agrag-common-data_models-discovery-DiscoveryHit}

Bases: <code>BaseModel</code>, <code>Generic\[[RecordT](RecordT.md)\]</code>

One hit of one ranked list.

**Attributes:**

- [**rank**](#agrag-common-data_models-discovery-DiscoveryHit-rank) (<code>int</code>) – The position in the list, from 1.
- [**score**](#agrag-common-data_models-discovery-DiscoveryHit-score) (<code>float</code>) – The native score of the list's method. Higher ranks first.
- [**matched_text**](#agrag-common-data_models-discovery-DiscoveryHit-matched_text) (<code>str</code>) – The text of the record that got this score.
- [**matched_as**](#agrag-common-data_models-discovery-DiscoveryHit-matched_as) (<code>Literal['name', 'group_name', 'alias'] | None</code>) – For an exact match, whether the text is the shown name, another
  name of the group, or an alias.
- [**matched_id**](#agrag-common-data_models-discovery-DiscoveryHit-matched_id) (<code>str | None</code>) – The group member the text belongs to, for an entity.
- [**record**](#agrag-common-data_models-discovery-DiscoveryHit-record) (<code>[RecordT](RecordT.md)</code>) – What was found.

## `matched_as` \{#agrag-common-data_models-discovery-DiscoveryHit-matched_as}

```python
matched_as: Literal['name', 'group_name', 'alias'] | None = None
```

## `matched_id` \{#agrag-common-data_models-discovery-DiscoveryHit-matched_id}

```python
matched_id: str | None = None
```

## `matched_text` \{#agrag-common-data_models-discovery-DiscoveryHit-matched_text}

```python
matched_text: str
```

## `rank` \{#agrag-common-data_models-discovery-DiscoveryHit-rank}

```python
rank: int
```

## `record` \{#agrag-common-data_models-discovery-DiscoveryHit-record}

```python
record: RecordT
```

## `score` \{#agrag-common-data_models-discovery-DiscoveryHit-score}

```python
score: float
```
