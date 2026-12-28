---
title: agrag.embedding.readiness.ModelReadiness
sidebar_label: ModelReadiness
---

# `agrag.embedding.readiness.ModelReadiness` \{#agrag-embedding-readiness-ModelReadiness}

Bases: <code>BaseModel</code>

The result of preparing the embedding model artifact.

**Attributes:**

- [**state**](#agrag-embedding-readiness-ModelReadiness-state) (<code>Literal['ready', 'failed']</code>) – `ready` when a verified snapshot is cached, or `failed` after
  a preparation whose attempts all failed.
- [**cause**](#agrag-embedding-readiness-ModelReadiness-cause) (<code>str | None</code>) – Why the artifact is not ready. Set when `state` is `failed`.

## `cause` \{#agrag-embedding-readiness-ModelReadiness-cause}

```python
cause: str | None = None
```

## `state` \{#agrag-embedding-readiness-ModelReadiness-state}

```python
state: Literal['ready', 'failed']
```
