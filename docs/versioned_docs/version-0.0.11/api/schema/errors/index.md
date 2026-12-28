---
title: agrag.schema.errors
sidebar_label: errors
---

# `agrag.schema.errors` \{#agrag-schema-errors}

Errors that the schema loader raises.

**Classes:**

- [**Issues**](Issues.md) – Collects issues so that one load reports every problem.
- [**SchemaChangeError**](SchemaChangeError.md) – A new schema removes or tightens what the stored schema allows.
- [**SchemaError**](SchemaError.md) – The base class for every schema-loader error.
- [**SchemaIssue**](SchemaIssue.md) – One problem found in a schema source.
- [**SchemaLoadError**](SchemaLoadError.md) – A schema source is invalid.
- [**StaleSchemaError**](StaleSchemaError.md) – The stored schema changed after a writer started using an older one.
- [**StoredSchemaError**](StoredSchemaError.md) – A graph's stored schema is missing or a change to it was refused.
- [**StoredSchemaMissingError**](StoredSchemaMissingError.md) – The graph has no stored schema. Open it with `Graph.open` first.
- [**UnknownSchemaNameError**](UnknownSchemaNameError.md) – A read named an entity label or relation type the schema does not declare.
