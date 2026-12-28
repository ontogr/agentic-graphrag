---
title: agrag.evidence.expand
sidebar_label: expand
---

# `agrag.evidence.expand` \{#agrag-evidence-expand}

Read the immediate connections of entities, relations, claims and passages.

The operation takes one step from any number of records. Each kind of connection is
read once for all the records that need it, only when it is requested, and returned
whole in a fixed order for each record. The rules for what is visible are those of
inspection and discovery, and a passage keeps the neighbours that document
navigation gives it. The words of a passage are neither returned nor loaded.

**Classes:**

- [**AddressError**](AddressError.md) – An id of a visible document does not name one record. The message says why.

**Functions:**

- [**expand**](expand-ref.md) – Return the immediate connections of one record, one complete list a kind.
- [**expand_many**](expand_many.md) – Return what `expand` returns for each record, with shared reads.
