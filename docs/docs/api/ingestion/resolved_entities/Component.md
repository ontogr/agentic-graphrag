---
title: agrag.ingestion.resolved_entities.Component
sidebar_label: Component
---

# `agrag.ingestion.resolved_entities.Component` \{#agrag-ingestion-resolved_entities-Component}

Bases: <code>BaseModel</code>

One active-match component reached from a set of seeds.

**Attributes:**

- [**members**](#agrag-ingestion-resolved_entities-Component-members) (<code>dict\[str, dict\[str, Any\]\]</code>) – Node property dicts keyed by entity id.
- [**seeds**](#agrag-ingestion-resolved_entities-Component-seeds) (<code>list\[str\]</code>) – Ids of the supplied seeds that lie in this component.

## `members` \{#agrag-ingestion-resolved_entities-Component-members}

```python
members: dict[str, dict[str, Any]]
```

## `seeds` \{#agrag-ingestion-resolved_entities-Component-seeds}

```python
seeds: list[str]
```
