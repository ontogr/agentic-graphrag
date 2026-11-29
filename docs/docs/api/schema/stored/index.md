---
title: agrag.schema.stored
sidebar_label: stored
---

# `agrag.schema.stored` \{#agrag-schema-stored}

Read, write, and compare the schema stored in a graph.

**Functions:**

- [**read_stored_schema**](read_stored_schema.md) – Return the schema stored in the graph, or None when none was stored.
- [**require_stored_schema**](require_stored_schema.md) – Return the stored schema, raising when the graph has none.
- [**schema_changes**](schema_changes.md) – Return one line per removal or tightening that `new` makes to `stored`.
- [**stored_schema_fingerprint**](stored_schema_fingerprint.md) – Hash the published schema, including descriptions and declaration order.
- [**write_stored_schema**](write_stored_schema.md) – Publish `schema` as the graph's current schema.

**Attributes:**

- [**NO_SCHEMA_FINGERPRINT**](NO_SCHEMA_FINGERPRINT.md) – Expected fingerprint for a publication that requires no stored schema.
