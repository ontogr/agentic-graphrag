---
title: agrag.ingestion.resolve.candidate_source.GraphCandidateSource
sidebar_label: GraphCandidateSource
---

# `agrag.ingestion.resolve.candidate_source.GraphCandidateSource` \{#agrag-ingestion-resolve-candidate_source-GraphCandidateSource}

```python
GraphCandidateSource(*, graph_store:GraphStore, embedder:Embedder, limit:int = 50, vector_store:VectorStore | None = None) -> None
```

Search persisted entities globally with ANN over the configured indexes.

**Functions:**

- [**global_candidates_for**](#agrag-ingestion-resolve-candidate_source-GraphCandidateSource-global_candidates_for) – Return persisted entities found by the native vector search.

**Attributes:**

- [**embedder**](#agrag-ingestion-resolve-candidate_source-GraphCandidateSource-embedder) –
- [**graph_store**](#agrag-ingestion-resolve-candidate_source-GraphCandidateSource-graph_store) –
- [**limit**](#agrag-ingestion-resolve-candidate_source-GraphCandidateSource-limit) –
- [**vector_store**](#agrag-ingestion-resolve-candidate_source-GraphCandidateSource-vector_store) –

## `embedder` \{#agrag-ingestion-resolve-candidate_source-GraphCandidateSource-embedder}

```python
embedder = embedder
```

## `global_candidates_for` \{#agrag-ingestion-resolve-candidate_source-GraphCandidateSource-global_candidates_for}

```python
global_candidates_for(mention:ExtractedEntity) -> list[tuple[Entity, float]]
```

Return persisted entities found by the native vector search.

Each candidate is paired with the cosine similarity of the
`VectorHit` it came from. The association is keyed by hit id, never
by position: either branch can drop an entity (malformed payload,
label mismatch, failed load) without dropping the corresponding
score, so zipping the two lists positionally would silently shift
scores onto the wrong entities.

**Returns:**

- <code>list\[tuple\[[Entity](../../../common/data_models/entity/Entity-ref.md), float\]\]</code> – `(Entity, score)` pairs in hit order. `score` is `0.0` for
- <code>list\[tuple\[[Entity](../../../common/data_models/entity/Entity-ref.md), float\]\]</code> – an entity whose id is absent from the hit map, which should not
- <code>list\[tuple\[[Entity](../../../common/data_models/entity/Entity-ref.md), float\]\]</code> – happen since candidate ids come from those same hits.

**Raises:**

- <code>Exception</code> – The embedding, the vector search, or the graph read
  failed. An empty list means the search ran and found no
  candidate.

## `graph_store` \{#agrag-ingestion-resolve-candidate_source-GraphCandidateSource-graph_store}

```python
graph_store = graph_store
```

## `limit` \{#agrag-ingestion-resolve-candidate_source-GraphCandidateSource-limit}

```python
limit = limit
```

## `vector_store` \{#agrag-ingestion-resolve-candidate_source-GraphCandidateSource-vector_store}

```python
vector_store = vector_store
```
