---
title: agrag.embedding.readiness.ModelReadiness
sidebar_label: ModelReadiness
---

# `agrag.embedding.readiness.ModelReadiness` \{#agrag-embedding-readiness-ModelReadiness}

Bases: <code>BaseModel</code>

The state of the embedding model artifact.

**Attributes:**

- [**state**](#agrag-embedding-readiness-ModelReadiness-state) (<code>Literal['preparing', 'ready', 'failed']</code>) – `preparing` while a download holds the lock or before the
  first download, `ready` when a verified snapshot is cached, or
  `failed` after a preparation whose attempts all failed.
- [**cause**](#agrag-embedding-readiness-ModelReadiness-cause) (<code>str | None</code>) – Why the artifact is not ready. Set when `state` is `failed`,
  and `not downloaded yet` when `state` is `preparing` before
  the first download.

## `cause` \{#agrag-embedding-readiness-ModelReadiness-cause}

```python
cause: str | None = None
```

## `state` \{#agrag-embedding-readiness-ModelReadiness-state}

```python
state: Literal['preparing', 'ready', 'failed']
```
