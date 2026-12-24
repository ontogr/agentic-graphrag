---
title: agrag.evidence.discovery
sidebar_label: discovery
---

# `agrag.evidence.discovery` \{#agrag-evidence-discovery}

Look up entities and stated relations under a document scope.

A relation is returned only when a current passage in scope states it, and its
ends show the matched group of their entities.

**Classes:**

- [**Member**](Member.md) – The searchable fields of one stored entity.

**Functions:**

- [**check_types**](check_types.md) – Raise for the first entity or relation type that the schema lacks.
- [**endpoints_of**](endpoints_of.md) – Return the named end for each stored entity id.
- [**find_relations**](find_relations.md) – Return the stated relations that fit the given parts. Nothing is ranked.
- [**group_of**](group_of.md) – Return the visible group of one id. A malformed id has none.
- [**other_names**](other_names.md) – Return every member name of a group except the shown one.
- [**read_endpoints**](read_endpoints.md) – Return the named ends that are in scope, by stored entity id.
- [**read_members**](read_members.md) – Return the entities in scope by id, or only those with the given ids.
- [**read_relations**](read_relations.md) – Return every relation that a current passage in scope states, by id.
- [**relations_by_id**](relations_by_id.md) – Return the visible relation of each id. Both ids of a mirrored one give it.
- [**without_mirrors**](without_mirrors.md) – Return the relations with one record for each that is stored once each way.
