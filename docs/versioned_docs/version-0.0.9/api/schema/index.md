---
title: agrag.schema
sidebar_position: 16
---


# `agrag.schema` \{#agrag-schema}

Load, dump, and store schemas in a notation that is short to write.

**Modules:**

- [**canonical**](canonical/index.md) – The canonical dict form of a GraphSchema.
- [**errors**](errors/index.md) – Errors that the schema loader raises.
- [**formats**](formats/index.md) – Import and export schemas in other formats.
- [**loader**](loader/index.md) – Load a GraphSchema from a dict, a label list, JSON, YAML, a path or a preset.
- [**shorthand**](shorthand/index.md) – Readers that turn every accepted notation into canonical dicts.
- [**stored**](stored/index.md) – Read, write, and compare the schema stored in a graph.

**Classes:**

- [**SchemaChangeError**](errors/SchemaChangeError.md) – A new schema removes or tightens what the stored schema allows.
- [**SchemaError**](errors/SchemaError.md) – The base class for every schema-loader error.
- [**SchemaIssue**](errors/SchemaIssue.md) – One problem found in a schema source.
- [**SchemaLoadError**](errors/SchemaLoadError.md) – A schema source is invalid.
- [**StaleSchemaError**](errors/StaleSchemaError.md) – The stored schema changed after a writer started using an older one.
- [**StoredSchemaError**](errors/StoredSchemaError.md) – A graph's stored schema is missing or a change to it was refused.
- [**StoredSchemaMissingError**](errors/StoredSchemaMissingError.md) – The graph has no stored schema. Open it with `Graph.open` first.
- [**UnknownSchemaNameError**](errors/UnknownSchemaNameError.md) – A read named an entity label or relation type the schema does not declare.

**Functions:**

- [**dump_schema**](canonical/dump_schema.md) – Return the canonical dict form of a schema.
- [**load_schema**](loader/load_schema.md) – Load a schema from any accepted source.
