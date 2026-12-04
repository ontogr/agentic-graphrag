---
title: agrag.graphdb.relate.RelateGraphStore
sidebar_label: RelateGraphStore
---

# `agrag.graphdb.relate.RelateGraphStore` \{#agrag-graphdb-relate-RelateGraphStore}

```python
RelateGraphStore(*, settings:RelateSettings, tracer:Tracer | None = None) -> None
```

Bases: <code>[CypherGraphStore](../cypher_store/CypherGraphStore.md)</code>

A file-backed store with one Relate connection and serial transactions.

Register relationship types before using them in a transaction. The store
provisions their constraints before the callback starts. A running native
statement cannot be interrupted, so cancellation waits for it to finish.

**Functions:**

- [**blocked_candidate_keys**](#agrag-graphdb-relate-RelateGraphStore-blocked_candidate_keys) – Return keys with a committed candidate that is not pending.
- [**close**](#agrag-graphdb-relate-RelateGraphStore-close) – Close the connection and release the graph directory.
- [**connect**](#agrag-graphdb-relate-RelateGraphStore-connect) – Open the local database with full durability.
- [**ensure_fulltext_index**](#agrag-graphdb-relate-RelateGraphStore-ensure_fulltext_index) – Create an index over the given text properties.
- [**ensure_unique_constraint**](#agrag-graphdb-relate-RelateGraphStore-ensure_unique_constraint) – Make a combination of node properties unique.
- [**ensure_vector_index**](#agrag-graphdb-relate-RelateGraphStore-ensure_vector_index) – Create a vector index and verify its dimensions and similarity.
- [**execute_read**](#agrag-graphdb-relate-RelateGraphStore-execute_read) – Return plain result rows, with an optional timeout in seconds.
- [**execute_write**](#agrag-graphdb-relate-RelateGraphStore-execute_write) – Run a write, checking the Cutover Job lease in the same transaction.
- [**fulltext_copy_set**](#agrag-graphdb-relate-RelateGraphStore-fulltext_copy_set) – Return `SET` clauses a backend needs to keep text searchable.
- [**fulltext_search_call**](#agrag-graphdb-relate-RelateGraphStore-fulltext_search_call) – Build a call to the native full-text index.
- [**list_indexes**](#agrag-graphdb-relate-RelateGraphStore-list_indexes) – Return the indexes in the database and their readiness.
- [**node_write_extra_set**](#agrag-graphdb-relate-RelateGraphStore-node_write_extra_set) – Return extra `SET` clauses that every node upsert must carry.
- [**register_labels**](#agrag-graphdb-relate-RelateGraphStore-register_labels) – Add labels to this instance's known-label set.
- [**register_relation_types**](#agrag-graphdb-relate-RelateGraphStore-register_relation_types) – Add types to this instance's known-relation-type set.
- [**run_in_transaction**](#agrag-graphdb-relate-RelateGraphStore-run_in_transaction) – Run a callback once, then commit or roll back its writes.
- [**session**](#agrag-graphdb-relate-RelateGraphStore-session) – Return the store as an async session without exposing the connection.
- [**setup_constraints**](#agrag-graphdb-relate-RelateGraphStore-setup_constraints) – Create identity constraints and indexes for known graph types.
- [**setup_indexes**](#agrag-graphdb-relate-RelateGraphStore-setup_indexes) – Use the indexes already created by schema setup.
- [**shortest_path_distance_query**](#agrag-graphdb-relate-RelateGraphStore-shortest_path_distance_query) – Build the Cypher that measures the shortest committed path.
- [**upsert_candidates**](#agrag-graphdb-relate-RelateGraphStore-upsert_candidates) – Write candidates without changing nodes that already exist.
- [**upsert_nodes**](#agrag-graphdb-relate-RelateGraphStore-upsert_nodes) – Write or merge nodes, honoring each record's full label set.
- [**upsert_relations**](#agrag-graphdb-relate-RelateGraphStore-upsert_relations) – Write or merge relationships between existing nodes.
- [**vector_search**](#agrag-graphdb-relate-RelateGraphStore-vector_search) – Search nodes by dense vector using the native vector index.
- [**vector_search_call**](#agrag-graphdb-relate-RelateGraphStore-vector_search_call) – Build a call to the native vector index.
- [**vector_value**](#agrag-graphdb-relate-RelateGraphStore-vector_value) – Wrap a Cypher expression that holds an embedding for a property write.

**Attributes:**

- [**fulltext_uses_plain_terms**](#agrag-graphdb-relate-RelateGraphStore-fulltext_uses_plain_terms) –
- [**graph_dir**](#agrag-graphdb-relate-RelateGraphStore-graph_dir) (<code>Path</code>) – The project graph folder this store uses, resolved from its settings.
- [**rolls_back_failed_transactions**](#agrag-graphdb-relate-RelateGraphStore-rolls_back_failed_transactions) –

## `blocked_candidate_keys` \{#agrag-graphdb-relate-RelateGraphStore-blocked_candidate_keys}

```python
blocked_candidate_keys(keys:Sequence[str]) -> set[str]
```

Return keys with a committed candidate that is not pending.

## `close` \{#agrag-graphdb-relate-RelateGraphStore-close}

```python
close() -> None
```

Close the connection and release the graph directory.

## `connect` \{#agrag-graphdb-relate-RelateGraphStore-connect}

```python
connect() -> None
```

Open the local database with full durability.

**Raises:**

- <code>[GraphStoreBusyError](../errors/GraphStoreBusyError.md)</code> – Another writer has the graph open.

## `ensure_fulltext_index` \{#agrag-graphdb-relate-RelateGraphStore-ensure_fulltext_index}

```python
ensure_fulltext_index(*, label:str, properties:Sequence[str]) -> None
```

Create an index over the given text properties.

## `ensure_unique_constraint` \{#agrag-graphdb-relate-RelateGraphStore-ensure_unique_constraint}

```python
ensure_unique_constraint(*, label:str, properties:Sequence[str]) -> None
```

Make a combination of node properties unique.

## `ensure_vector_index` \{#agrag-graphdb-relate-RelateGraphStore-ensure_vector_index}

```python
ensure_vector_index(*, label:str, vector_property:str, dimensions:int, distance:Distance) -> None
```

Create a vector index and verify its dimensions and similarity.

## `execute_read` \{#agrag-graphdb-relate-RelateGraphStore-execute_read}

```python
execute_read(query:str, parameters:Mapping[str, Any] | None = None, *, timeout:float | None = None) -> list[dict[str, Any]]
```

Return plain result rows, with an optional timeout in seconds.

## `execute_write` \{#agrag-graphdb-relate-RelateGraphStore-execute_write}

```python
execute_write(query:str, parameters:Mapping[str, Any] | None = None) -> list[dict[str, Any]]
```

Run a write, checking the Cutover Job lease in the same transaction.

## `fulltext_copy_set` \{#agrag-graphdb-relate-RelateGraphStore-fulltext_copy_set}

```python
fulltext_copy_set(alias:str, source:str, properties:Iterable[str]) -> str
```

Return `SET` clauses a backend needs to keep text searchable.

**Parameters:**

- **alias** (<code>str</code>) – The Cypher variable of the node being written.
- **source** (<code>str</code>) – A Cypher map expression that holds the written properties.
- **properties** (<code>Iterable\[str\]</code>) – The text properties that have a full-text index.

**Returns:**

- <code>str</code> – Clauses to add to the write, or an empty string when the backend
- <code>str</code> – searches the stored text directly.

## `fulltext_search_call` \{#agrag-graphdb-relate-RelateGraphStore-fulltext_search_call}

```python
fulltext_search_call(*, label:str, properties:Sequence[str]) -> SearchCall
```

Build a call to the native full-text index.

## `fulltext_uses_plain_terms` \{#agrag-graphdb-relate-RelateGraphStore-fulltext_uses_plain_terms}

```python
fulltext_uses_plain_terms = True
```

## `graph_dir` \{#agrag-graphdb-relate-RelateGraphStore-graph_dir}

```python
graph_dir: Path
```

The project graph folder this store uses, resolved from its settings.

## `list_indexes` \{#agrag-graphdb-relate-RelateGraphStore-list_indexes}

```python
list_indexes(*, timeout:float | None = None) -> list[IndexInfo]
```

Return the indexes in the database and their readiness.

## `node_write_extra_set` \{#agrag-graphdb-relate-RelateGraphStore-node_write_extra_set}

```python
node_write_extra_set() -> str
```

Return extra `SET` clauses that every node upsert must carry.

**Returns:**

- <code>str</code> – Clauses for a node upsert query, which can read `record.properties`,
- <code>str</code> – or an empty string when the backend stores the properties as given.

## `register_labels` \{#agrag-graphdb-relate-RelateGraphStore-register_labels}

```python
register_labels(labels:Sequence[str]) -> None
```

Add labels to this instance's known-label set.

**Parameters:**

- **labels** (<code>Sequence\[str\]</code>) – The labels to register. Each must be a safe Cypher
  identifier.

**Raises:**

- <code>ValueError</code> – Any label is not a safe identifier.

## `register_relation_types` \{#agrag-graphdb-relate-RelateGraphStore-register_relation_types}

```python
register_relation_types(types:Sequence[str]) -> None
```

Add types to this instance's known-relation-type set.

**Parameters:**

- **types** (<code>Sequence\[str\]</code>) – The relationship types to register. Each must be a safe
  Cypher identifier.

**Raises:**

- <code>ValueError</code> – Any type is not a safe identifier.

## `rolls_back_failed_transactions` \{#agrag-graphdb-relate-RelateGraphStore-rolls_back_failed_transactions}

```python
rolls_back_failed_transactions = True
```

## `run_in_transaction` \{#agrag-graphdb-relate-RelateGraphStore-run_in_transaction}

```python
run_in_transaction(work:Callable[[GraphStoreTransaction], Awaitable[_T]]) -> _T
```

Run a callback once, then commit or roll back its writes.

## `session` \{#agrag-graphdb-relate-RelateGraphStore-session}

```python
session() -> AbstractAsyncContextManager[RelateGraphStore]
```

Return the store as an async session without exposing the connection.

## `setup_constraints` \{#agrag-graphdb-relate-RelateGraphStore-setup_constraints}

```python
setup_constraints() -> None
```

Create identity constraints and indexes for known graph types.

## `setup_indexes` \{#agrag-graphdb-relate-RelateGraphStore-setup_indexes}

```python
setup_indexes() -> None
```

Use the indexes already created by schema setup.

## `shortest_path_distance_query` \{#agrag-graphdb-relate-RelateGraphStore-shortest_path_distance_query}

```python
shortest_path_distance_query() -> str
```

Build the Cypher that measures the shortest committed path.

**Returns:**

- <code>str</code> – A parameterized query expecting `$seed_ids` and `$target_ids`
- <code>str</code> – that returns a `dist` for each pair joined by a path.

## `upsert_candidates` \{#agrag-graphdb-relate-RelateGraphStore-upsert_candidates}

```python
upsert_candidates(candidates:Sequence[CandidateRecord], *, batch_size:int = 256, pending_job_id:UUID | None = None) -> UpsertResult
```

Write candidates without changing nodes that already exist.

## `upsert_nodes` \{#agrag-graphdb-relate-RelateGraphStore-upsert_nodes}

```python
upsert_nodes(label:str, nodes:Sequence[NodeRecord], *, batch_size:int = 256, pending_job_id:UUID | None = None, deferred:DeferredWrites | None = None) -> UpsertResult
```

Write or merge nodes, honoring each record's full label set.

`label` names the batch for constraint/index bookkeeping, matching
every other tracked label; the labels actually written to a node come
from `NodeRecord.labels`, which may name more than one label (for
example a node that is both `Chunk` and `Entity`). Records with
different label sets are grouped and written with separate `MERGE`
queries, since Cypher requires labels to be literal in the query text
rather than a runtime parameter, so `batch_size` chunks apply within
each group rather than across the whole call.

`pending_job_id` tags only the nodes this call creates. A write that
reaches a node the job did not create is not applied and is added to
`deferred`, so a job's rollback cannot change data committed earlier.

**Returns:**

- <code>[UpsertResult](../../common/data_models/graph_record/UpsertResult.md)</code> – The number written or deferred, and one failure entry for each
- <code>[UpsertResult](../../common/data_models/graph_record/UpsertResult.md)</code> – isolated record.

**Raises:**

- <code>ValueError</code> – `batch_size` is not positive, or `deferred` is
  missing while `pending_job_id` is set.

## `upsert_relations` \{#agrag-graphdb-relate-RelateGraphStore-upsert_relations}

```python
upsert_relations(relations:Sequence[RelationRecord], *, batch_size:int = 256, pending_job_id:UUID | None = None, deferred:DeferredWrites | None = None) -> UpsertResult
```

Write or merge relationships between existing nodes.

Relationship identity is each record's `id`, not its endpoints: see
`upsert_relation_query` for how endpoint changes and same-id
parallel relationships are handled. `pending_job_id` tags only the
relationships this call creates. A write that reaches a relationship
the job did not create is not applied and is added to `deferred`.

**Returns:**

- <code>[UpsertResult](../../common/data_models/graph_record/UpsertResult.md)</code> – The number written or deferred, and one failure entry for each
- <code>[UpsertResult](../../common/data_models/graph_record/UpsertResult.md)</code> – isolated record.

**Raises:**

- <code>ValueError</code> – `batch_size` is not positive, or `deferred` is
  missing while `pending_job_id` is set.

## `vector_search` \{#agrag-graphdb-relate-RelateGraphStore-vector_search}

```python
vector_search(*, label:str, vector_property:str, query_vector:Sequence[float], limit:int = 10, filters:dict[str, Any] | None = None) -> list[VectorHit]
```

Search nodes by dense vector using the native vector index.

A label with no provisioned vector index has nothing to search,
so an absent index returns an empty result list rather than a
driver error.

The native index selects candidates before pending and caller filters
apply, so a plain `k=limit` call can
return fewer matches than actually exist. This escalates `k` and
retries until `limit` visible hits come back or the escalation
reaches `_VECTOR_SEARCH_MAX_K`.

**Raises:**

- <code>ValueError</code> – `limit` is not positive. Validation runs before
  the backend query.

## `vector_search_call` \{#agrag-graphdb-relate-RelateGraphStore-vector_search_call}

```python
vector_search_call(*, label:str, vector_property:str) -> SearchCall
```

Build a call to the native vector index.

## `vector_value` \{#agrag-graphdb-relate-RelateGraphStore-vector_value}

```python
vector_value(expression:str) -> str
```

Wrap a Cypher expression that holds an embedding for a property write.

**Parameters:**

- **expression** (<code>str</code>) – A Cypher expression that evaluates to a list of floats.

**Returns:**

- <code>str</code> – The expression to assign to a vector property. Backends that store
- <code>str</code> – a plain float list return `expression` unchanged.
