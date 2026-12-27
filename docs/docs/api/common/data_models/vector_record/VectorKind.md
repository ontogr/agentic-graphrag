---
title: agrag.common.data_models.vector_record.VectorKind
sidebar_label: VectorKind
---

# `agrag.common.data_models.vector_record.VectorKind` \{#agrag-common-data_models-vector_record-VectorKind}

Bases: <code>StrEnum</code>

Collections for chunks, claims, raw entities, communities and relations.

Each member names the external collection that holds one kind of vector. A
relation record holds the embedding of one text of a relation, and its id is
the text id.

**Attributes:**

- [**CHUNK**](#agrag-common-data_models-vector_record-VectorKind-CHUNK) –
- [**CLAIM**](#agrag-common-data_models-vector_record-VectorKind-CLAIM) –
- [**COMMUNITY**](#agrag-common-data_models-vector_record-VectorKind-COMMUNITY) –
- [**ENTITY**](#agrag-common-data_models-vector_record-VectorKind-ENTITY) –
- [**RELATION**](#agrag-common-data_models-vector_record-VectorKind-RELATION) –

## `CHUNK` \{#agrag-common-data_models-vector_record-VectorKind-CHUNK}

```python
CHUNK = 'chunks'
```

## `CLAIM` \{#agrag-common-data_models-vector_record-VectorKind-CLAIM}

```python
CLAIM = 'claims'
```

## `COMMUNITY` \{#agrag-common-data_models-vector_record-VectorKind-COMMUNITY}

```python
COMMUNITY = 'communities'
```

## `ENTITY` \{#agrag-common-data_models-vector_record-VectorKind-ENTITY}

```python
ENTITY = 'entities'
```

## `RELATION` \{#agrag-common-data_models-vector_record-VectorKind-RELATION}

```python
RELATION = 'relations'
```
