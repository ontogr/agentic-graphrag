---
title: agrag.evidence.entities.entity_search
sidebar_label: entity_search
---

# `agrag.evidence.entities.entity_search` \{#agrag-evidence-entities-entity_search}

```python
entity_search(store:GraphStore, embedder:Embedder, query:str, *, scope:frozenset[str], labels:Sequence[str] | None = None, mode:EvidenceSearchMode = EvidenceSearchMode.HYBRID, limit:int = DEFAULT_SEARCH_LIMIT, support_limit:int = DEFAULT_SUPPORT_LIMIT, vector_store:VectorStore | None = None, settings:RetrievalSettings | None = None, include_derived:bool = True, timeout:float | None = None) -> EntityResult
```

Find up to `limit` entities that match a query by name or by meaning.

The lexical leg matches the words of the query against the `name` of each
entity. The semantic leg embeds the query and searches the `embedding` of
each entity. The hybrid mode runs both and fuses the rankings with reciprocal
rank fusion, or delegates fusion to an external store. A missing or offline
index or vector collection gives `index_not_ready`.

An entity is returned only when a passage in `scope` mentions it. Its
`support` lists up to `support_limit` visible passages, as evidence ids.
An entity with passages in scope and no visible passage is returned with kind
`unsupported` and an empty support list.

Matched entities are returned as one hit per group, shown by the member with
the most passages in scope. The hit has the passages and properties of all
its members and takes the best rank of them. `limit` counts hits, so it
counts groups.

**Parameters:**

- **store** (<code>[GraphStore](../../graphdb/base/GraphStore.md)</code>) – The graph store to search.
- **embedder** (<code>[Embedder](../../embedding/base/Embedder.md)</code>) – Embeds the query for the semantic leg. The lexical leg does not
  use it.
- **query** (<code>str</code>) – The query text. Lucene syntax is not applied: each word is searched
  as a plain term.
- **scope** (<code>frozenset\[str\]</code>) – Keys of the documents whose passages may be used.
- **labels** (<code>Sequence\[str\] | None</code>) – The entity labels to search. None searches every entity type
  declared in the schema stored in the graph.
- **mode** (<code>[EvidenceSearchMode](../../common/data_models/evidence/EvidenceSearchMode.md)</code>) – Which legs to run.
- **limit** (<code>int</code>) – The most entities to return. Must be positive.
- **support_limit** (<code>int</code>) – The most supporting passages listed for each entity. Must
  be positive.
- **include_derived** (<code>bool</code>) – Whether to include derived relations adjacent to each
  returned entity.
- **vector_store** (<code>[VectorStore](../../vectordb/base/VectorStore.md) | None</code>) – Optional external vector store. Placement is not validated
  by this function.
- **settings** (<code>[RetrievalSettings](../../retrieval/settings/RetrievalSettings.md) | None</code>) – Fusion configuration. None uses the defaults.
- **timeout** (<code>float | None</code>) – Server-side transaction timeout in seconds for each store read.
  None uses the server's default.

**Returns:**

- <code>[EntityResult](../../common/data_models/entity_search/EntityResult.md)</code> – The entities, best first, with the status and the index state.

**Raises:**

- <code>ValueError</code> – `limit` or `support_limit` is not positive.
- <code>[StoredSchemaMissingError](../../schema/errors/StoredSchemaMissingError.md)</code> – The graph has no stored schema.
- <code>[UnknownSchemaNameError](../../schema/errors/UnknownSchemaNameError.md)</code> – A supplied label is not declared.
