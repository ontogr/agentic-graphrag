---
title: agrag.graphdb
sidebar_position: 7
---


# `agrag.graphdb` \{#agrag-graphdb}

Graph storage backends and the build shortcut.

**Modules:**

- [**base**](base/index.md) – The GraphStore abstraction and its build shortcut helpers.
- [**cypher_store**](cypher_store/index.md) – Write and bookkeeping logic shared by graph stores that speak Cypher.
- [**entities**](entities/index.md) – Load persisted entities by id.
- [**entity_groups**](entity_groups/index.md) – Read the groups that entity matches form.
- [**errors**](errors/index.md) – Errors that the graph-store layer raises.
- [**falkordb**](falkordb/index.md) – FalkorDB graph-store backend.
- [**location**](location/index.md) – Resolve the project directory used by an embedded graph.
- [**neo4j**](neo4j/index.md) – Neo4j graph-store backend.
- [**relate**](relate/index.md) – Embedded graph storage using Relate.
- [**serialize**](serialize/index.md) – Convert graph records to driver parameters and graph node rows to models.
- [**settings**](settings/index.md) – Settings for the graph-store backends.

**Classes:**

- [**FalkorDBGraphStore**](falkordb/FalkorDBGraphStore.md) – A `GraphStore` backed by FalkorDB, using native vector indexes.
- [**FalkorDBSettings**](settings/FalkorDBSettings.md) – FalkorDB connection configuration.
- [**GraphStore**](base/GraphStore.md) – A graph database backend: schema, writes, and native vector search.
- [**GraphStoreBusyError**](errors/GraphStoreBusyError.md) – Another writer has the embedded graph open.
- [**GraphStoreError**](errors/GraphStoreError.md) – The base class for every graph-store error.
- [**GraphStoreMissingExtraError**](errors/GraphStoreMissingExtraError.md) – A graph store exists, but its package extra is not installed.
- [**Neo4jGraphStore**](neo4j/Neo4jGraphStore.md) – A `GraphStore` backed by Neo4j, using native vector indexes.
- [**Neo4jSettings**](settings/Neo4jSettings.md) – Neo4j connection configuration.
- [**RelateGraphStore**](relate/RelateGraphStore.md) – A file-backed store with one Relate connection and serial transactions.
- [**RelateSettings**](settings/RelateSettings.md) – Settings for an embedded Relate database.

**Functions:**

- [**build_graph_store**](build_graph_store.md) – Build a graph store from a backend name, or return one unchanged.

**Attributes:**

- [**DEFAULT_GRAPH_STORE**](DEFAULT_GRAPH_STORE.md) (<code>[GraphStoreName](GraphStoreName.md)</code>) –
- [**GraphStoreName**](GraphStoreName.md) –
