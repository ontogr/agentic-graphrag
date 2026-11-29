---
title: agrag.schema.errors.StaleSchemaError
sidebar_label: StaleSchemaError
---

# `agrag.schema.errors.StaleSchemaError` \{#agrag-schema-errors-StaleSchemaError}

```python
StaleSchemaError(*, expected:str | None, current:str | None) -> None
```

Bases: <code>[StoredSchemaError](StoredSchemaError.md)</code>

The stored schema changed after a writer started using an older one.

**Attributes:**

- [**expected**](#agrag-schema-errors-StaleSchemaError-expected) – The fingerprint the writer expected, or None for a first
  publication.
- [**current**](#agrag-schema-errors-StaleSchemaError-current) – The fingerprint found at the write boundary, or None when
  there was no stored schema.

## `current` \{#agrag-schema-errors-StaleSchemaError-current}

```python
current = current
```

## `expected` \{#agrag-schema-errors-StaleSchemaError-expected}

```python
expected = expected
```
