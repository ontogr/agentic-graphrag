---
title: agrag.eval.resolution.run_resolver_detailed
sidebar_label: run_resolver_detailed
---

# `agrag.eval.resolution.run_resolver_detailed` \{#agrag-eval-resolution-run_resolver_detailed}

```python
run_resolver_detailed(resolver:Resolver, mentions:Sequence[str], *, label:str = 'Organization') -> tuple[ClusterAssignment, ResolutionResult]
```

Resolve mention strings and return the clusters plus raw evidence.

Each mention becomes one entity in its own chunk, with the mention text as
the entity text. Chunk ids come from the mention position, so runs are
repeatable.

**Parameters:**

- **resolver** (<code>[Resolver](../../ingestion/resolve/resolver/Resolver-ref.md)</code>) – The resolver under test.
- **mentions** (<code>Sequence\[str\]</code>) – The mention texts.
- **label** (<code>str</code>) – The entity label given to every mention.

**Returns:**

- <code>[ClusterAssignment](ClusterAssignment.md)</code> – The predicted clusters with the counts of matches per comparator, and
- <code>[ResolutionResult](../../ingestion/resolve/resolver/ResolutionResult.md)</code> – the raw `ResolutionResult` whose match records carry the comparator
- <code>tuple\[[ClusterAssignment](ClusterAssignment.md), [ResolutionResult](../../ingestion/resolve/resolver/ResolutionResult.md)\]</code> – that confirmed each pair.
