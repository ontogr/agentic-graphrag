---
title: agrag.evidence.entities.explore_relationships
sidebar_label: explore_relationships
---

# `agrag.evidence.entities.explore_relationships` \{#agrag-evidence-entities-explore_relationships}

```python
explore_relationships(store:GraphStore, entity_id:str, *, scope:frozenset[str], relation_types:Sequence[str] | None = None, depth:int = 1, max_nodes:int = DEFAULT_MAX_NODES, max_edges:int = DEFAULT_MAX_EDGES, include_derived:bool = True, timeout:float | None = None) -> ExplorationResult
```

Explore the entity relations around one entity, within bounds.

The walk follows relations that join two entities. With `relation_types`
only those declared types are followed. Without it, every relation type the
stored schema declares is followed. Graph-owned names such as `MATCHES` are
not declared and are refused. An entity shows its own declared type, or the
nearest declared parent; a start with neither is unavailable. Both ends of a
relation must have effective types, and the pair must be allowed by the
stored schema. Hidden rows still count toward the per-frontier row limit.

A relation with a visible passage in scope is an assertion, and its passages
are listed in the edge. A relation without any passage is a path. A relation
whose passages are all superseded or out of scope is dropped.

Matched entities are walked as groups. The start may be a member or the
resolved entity, and both give the same result. A group is one node and
shows its members' other names. A relation between two members of one
group is left out. Relations with the same ends, type and direction are one
edge, with their passages combined.

The walk stops at the bound it hits first in each step, and `truncated_by`
names every bound that cut the walk. `depth` reports the bound when an
entity at the last depth has a connection to an entity that was not reached.

**Parameters:**

- **store** (<code>[GraphStore](../../graphdb/base/GraphStore.md)</code>) – The graph store to read.
- **entity_id** (<code>str</code>) – The id of the start entity, as a canonical UUID string.
- **scope** (<code>frozenset\[str\]</code>) – Keys of the documents whose passages may be used.
- **relation_types** (<code>Sequence\[str\] | None</code>) – The relation types to follow. None follows every schema
  relation type.
- **depth** (<code>int</code>) – How many relations to follow from the start entity. 1 or 2.
- **max_nodes** (<code>int</code>) – The most entities to return, not counting the start. Between 1
  and 200.
- **max_edges** (<code>int</code>) – The most edges to return. Between 1 and 200.
- **include_derived** (<code>bool</code>) – Whether derived relations are included in the walk.
- **timeout** (<code>float | None</code>) – Server-side transaction timeout in seconds for each store read.
  None uses the server's default.

**Returns:**

- <code>[ExplorationResult](../../common/data_models/entity_search/ExplorationResult.md)</code> – The nodes, edges and bounds. An unavailable or malformed start gives no
- <code>[ExplorationResult](../../common/data_models/entity_search/ExplorationResult.md)</code> – nodes or edges.

**Raises:**

- <code>ValueError</code> – `depth`, `max_nodes` or `max_edges` is outside its range.
- <code>[UnknownSchemaNameError](../../schema/errors/UnknownSchemaNameError.md)</code> – A relation type is not declared in the schema.
- <code>[StoredSchemaMissingError](../../schema/errors/StoredSchemaMissingError.md)</code> – The graph has no stored schema.
