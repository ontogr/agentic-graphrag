---
title: agrag.schema.errors.SchemaChangeError
sidebar_label: SchemaChangeError
---

# `agrag.schema.errors.SchemaChangeError` \{#agrag-schema-errors-SchemaChangeError}

```python
SchemaChangeError(changes:list[str]) -> None
```

Bases: <code>[StoredSchemaError](StoredSchemaError.md)</code>

A new schema removes or tightens what the stored schema allows.

**Attributes:**

- [**changes**](#agrag-schema-errors-SchemaChangeError-changes) – One line per refused change, in stored order.

## `changes` \{#agrag-schema-errors-SchemaChangeError-changes}

```python
changes = list(changes)
```
