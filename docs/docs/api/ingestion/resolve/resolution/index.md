---
title: agrag.ingestion.resolve.resolution
sidebar_label: resolution
---

# `agrag.ingestion.resolve.resolution` \{#agrag-ingestion-resolve-resolution}

Find the persisted raw entity of each mention, and group mentions by it.

Ingestion calls the functions here. Each mention is one name in one passage.

**Classes:**

- [**BatchResolution**](BatchResolution.md) – The outcome of resolving one batch of mentions.

**Functions:**

- [**find_exact_matches**](find_exact_matches.md) – Return each mention index's matching persisted Entity, if it has one.
- [**resolve_batch**](resolve_batch.md) – Find the persisted raw entity of each mention in one extraction batch.

**Attributes:**

- [**BUILTIN_RELATION_TYPES**](BUILTIN_RELATION_TYPES.md) –
