---
title: agrag.ingestion.resolve.exact_groups.exact_resolution_groups
sidebar_label: exact_resolution_groups
---

# `agrag.ingestion.resolve.exact_groups.exact_resolution_groups` \{#agrag-ingestion-resolve-exact_groups-exact_resolution_groups}

```python
exact_resolution_groups(mentions:list[ExtractedEntity], exact_matches:dict[int, Entity]) -> list[ResolutionGroup]
```

Group mentions that share one raw entity.

A mention with a persisted exact match joins every other mention that
resolves to the same raw Entity. Other mentions join only when their
labels, normalized names and passages match. Mentions of the same name in
different passages stay apart until matches join them.
