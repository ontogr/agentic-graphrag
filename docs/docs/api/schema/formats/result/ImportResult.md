---
title: agrag.schema.formats.result.ImportResult
sidebar_label: ImportResult
---

# `agrag.schema.formats.result.ImportResult` \{#agrag-schema-formats-result-ImportResult}

```python
ImportResult(schema:GraphSchema, warnings:list[FormatWarning] = list(), imported_descriptions:list[ImportedDescription] = list()) -> None
```

A schema read from another format, with everything the read lost.

**Attributes:**

- [**schema**](#agrag-schema-formats-result-ImportResult-schema) (<code>[GraphSchema](../../../common/data_models/graph_schema/GraphSchema.md)</code>) – The imported schema.
- [**warnings**](#agrag-schema-formats-result-ImportResult-warnings) (<code>list\[[FormatWarning](FormatWarning.md)\]</code>) – One entry for each dropped or changed element, in the
  order the importer found them. Empty when the import lost nothing.
- [**imported_descriptions**](#agrag-schema-formats-result-ImportResult-imported_descriptions) (<code>list\[[ImportedDescription](ImportedDescription.md)\]</code>) – Annotations used as descriptions, in import
  order. Empty when every description came from a name.

## `imported_descriptions` \{#agrag-schema-formats-result-ImportResult-imported_descriptions}

```python
imported_descriptions: list[ImportedDescription] = field(default_factory=list)
```

## `schema` \{#agrag-schema-formats-result-ImportResult-schema}

```python
schema: GraphSchema
```

## `warnings` \{#agrag-schema-formats-result-ImportResult-warnings}

```python
warnings: list[FormatWarning] = field(default_factory=list)
```
