---
title: agrag.ingestion.resolve.resolution.resolve_among
sidebar_label: resolve_among
---

# `agrag.ingestion.resolve.resolution.resolve_among` \{#agrag-ingestion-resolve-resolution-resolve_among}

```python
resolve_among(entities:list[Entity], *, embedder:Embedder, tracer:Tracer | None, max_llm_pairs:int, schema:GraphSchema | None = None, llm_concurrency:int = DEFAULT_LLM_CONCURRENCY, graph_store:GraphStore | None = None, llm_enabled:bool = True) -> ResolutionResult
```

Resolve a fixed set of persisted entities by comparing same-label pairs.

**Parameters:**

- **entities** (<code>list\[[Entity](../../../common/data_models/entity/Entity-ref.md)\]</code>) – The persisted entities to compare. Nothing outside this
  set is read or compared.
- **embedder** (<code>[Embedder](../../../embedding/base/Embedder.md)</code>) – Embeds entity names for fuzzy review.
- **tracer** (<code>Tracer | None</code>) – Traces the resolver.
- **max_llm_pairs** (<code>int</code>) – The most ambiguous pairs per label sent to the LLM.
- **schema** (<code>[GraphSchema](../../../common/data_models/graph_schema/GraphSchema.md) | None</code>) – Declared entity types. Each LLM request describes the types
  present in its pairs, with their descriptions.
- **llm_concurrency** (<code>int</code>) – Maximum simultaneous verification requests.
- **llm_enabled** (<code>bool</code>) – Whether ambiguous pairs may be sent to a server-side LLM.
- **graph_store** (<code>[GraphStore](../../../graphdb/base/GraphStore.md) | None</code>) – When set, blocks already stored for a pair keep it out
  of the comparison.

**Returns:**

- <code>[ResolutionResult](../resolver/ResolutionResult.md)</code> – The resolver result, indexed like `entities`.
