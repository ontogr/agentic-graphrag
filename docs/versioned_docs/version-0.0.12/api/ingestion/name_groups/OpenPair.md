---
title: agrag.ingestion.name_groups.OpenPair
sidebar_label: OpenPair
---

# `agrag.ingestion.name_groups.OpenPair` \{#agrag-ingestion-name_groups-OpenPair}

```python
OpenPair(id:str, asker:UUID, candidate:UUID, similarity:float) -> None
```

A pair of similar entities that nobody has compared yet.

**Attributes:**

- [**id**](#agrag-ingestion-name_groups-OpenPair-id) (<code>str</code>) – The id of the stored pair.
- [**asker**](#agrag-ingestion-name_groups-OpenPair-asker) (<code>UUID</code>) – The entity that asks.
- [**candidate**](#agrag-ingestion-name_groups-OpenPair-candidate) (<code>UUID</code>) – The entity it is compared with.
- [**similarity**](#agrag-ingestion-name_groups-OpenPair-similarity) (<code>float</code>) – How alike the two names are.

## `asker` \{#agrag-ingestion-name_groups-OpenPair-asker}

```python
asker: UUID
```

## `candidate` \{#agrag-ingestion-name_groups-OpenPair-candidate}

```python
candidate: UUID
```

## `id` \{#agrag-ingestion-name_groups-OpenPair-id}

```python
id: str
```

## `similarity` \{#agrag-ingestion-name_groups-OpenPair-similarity}

```python
similarity: float
```
