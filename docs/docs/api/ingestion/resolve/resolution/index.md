---
title: agrag.ingestion.resolve.resolution
sidebar_label: resolution
---

# `agrag.ingestion.resolve.resolution` \{#agrag-ingestion-resolve-resolution}

Resolve mentions and persisted entities against the graph.

Ingestion calls the functions here. They build the candidates, run one
`Resolver` pass, and return the result.

**Classes:**

- [**BatchResolution**](BatchResolution.md) – The outcome of resolving one batch of mentions.

**Functions:**

- [**find_exact_matches**](find_exact_matches.md) – Return each mention index's matching persisted Entity, if it has one.
- [**resolve_batch**](resolve_batch.md) – Resolve one extraction batch against itself and the persisted graph.

**Attributes:**

- [**BUILTIN_RELATION_TYPES**](BUILTIN_RELATION_TYPES.md) –
