---
title: agrag.ingestion.resolve.resolver.ResolutionResult
sidebar_label: ResolutionResult
---

# `agrag.ingestion.resolve.resolver.ResolutionResult` \{#agrag-ingestion-resolve-resolver-ResolutionResult}

Bases: <code>BaseModel</code>

The groups and non-exact evidence of one pass.

**Attributes:**

- [**groups**](#agrag-ingestion-resolve-resolver-ResolutionResult-groups) (<code>list\[[ResolutionGroup](ResolutionGroup.md)\]</code>) – One group per transitively connected mention set.
- [**matches**](#agrag-ingestion-resolve-resolver-ResolutionResult-matches) (<code>list\[[ResolvedMatch](ResolvedMatch.md)\]</code>) – Evidence for every confirmed non-exact pair.

## `groups` \{#agrag-ingestion-resolve-resolver-ResolutionResult-groups}

```python
groups: list[ResolutionGroup]
```

## `matches` \{#agrag-ingestion-resolve-resolver-ResolutionResult-matches}

```python
matches: list[ResolvedMatch]
```
