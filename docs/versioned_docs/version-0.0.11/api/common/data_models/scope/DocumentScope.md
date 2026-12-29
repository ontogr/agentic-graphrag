---
title: agrag.common.data_models.scope.DocumentScope
sidebar_label: DocumentScope
---

# `agrag.common.data_models.scope.DocumentScope` \{#agrag-common-data_models-scope-DocumentScope}

Bases: <code>BaseModel</code>

A parsed document scope.

**Attributes:**

- [**all_documents**](#agrag-common-data_models-scope-DocumentScope-all_documents) (<code>bool</code>) – True when `*` is among the entries. It makes every
  document visible regardless of the other fields.
- [**keys**](#agrag-common-data_models-scope-DocumentScope-keys) (<code>frozenset\[str\]</code>) – Exact document keys.
- [**prefixes**](#agrag-common-data_models-scope-DocumentScope-prefixes) (<code>frozenset\[str\]</code>) – Folder prefixes. A document key matches when it starts with
  one of them.

## `all_documents` \{#agrag-common-data_models-scope-DocumentScope-all_documents}

```python
all_documents: bool = False
```

## `keys` \{#agrag-common-data_models-scope-DocumentScope-keys}

```python
keys: frozenset[str] = frozenset()
```

## `prefixes` \{#agrag-common-data_models-scope-DocumentScope-prefixes}

```python
prefixes: frozenset[str] = frozenset()
```
