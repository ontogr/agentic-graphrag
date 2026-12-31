---
title: agrag.schema.errors.UnknownSchemaNameError
sidebar_label: UnknownSchemaNameError
---

# `agrag.schema.errors.UnknownSchemaNameError` \{#agrag-schema-errors-UnknownSchemaNameError}

```python
UnknownSchemaNameError(kind:str, name:str, valid:Sequence[str]) -> None
```

Bases: <code>[StoredSchemaError](StoredSchemaError.md)</code>, <code>ValueError</code>

A read named an entity label or relation type the schema does not declare.

**Attributes:**

- [**kind**](#agrag-schema-errors-UnknownSchemaNameError-kind) – `"entity label"` or `"relation type"`.
- [**name**](#agrag-schema-errors-UnknownSchemaNameError-name) – The name that was passed.
- [**valid**](#agrag-schema-errors-UnknownSchemaNameError-valid) – The declared names, sorted.

## `kind` \{#agrag-schema-errors-UnknownSchemaNameError-kind}

```python
kind = kind
```

## `name` \{#agrag-schema-errors-UnknownSchemaNameError-name}

```python
name = name
```

## `valid` \{#agrag-schema-errors-UnknownSchemaNameError-valid}

```python
valid = sorted(valid)
```
