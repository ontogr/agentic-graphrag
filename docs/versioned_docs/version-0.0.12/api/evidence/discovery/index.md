---
title: agrag.evidence.discovery
sidebar_label: discovery
---

# `agrag.evidence.discovery` \{#agrag-evidence-discovery}

Find entities, relations, claims and passages for one question, independently.

Every route reads its own records from the graph under the caller's scope. No
route takes input from another, so a failed or empty passage search leaves the
graph routes as they are. Lists are never merged, and a score has no meaning
outside its own list.

The graph routes compare the question with every eligible record. Nothing is cut
before ranking, and `limit` only bounds how many ranked hits come back. A list that
is cut gives a cursor that continues it.

A relation is returned only when a current passage in scope states it, and its
ends show the matched group of their entities.

**Classes:**

- [**Member**](Member.md) – The searchable fields of one stored entity.

**Functions:**

- [**check_types**](check_types.md) – Raise for the first entity or relation type that the schema lacks.
- [**discover**](discover.md) – Run the requested routes for one question and return each result separately.
- [**endpoints_of**](endpoints_of.md) – Return the named end for each stored entity id.
- [**entities_by_id**](entities_by_id.md) – Return the visible entity of each id, as discovery returns it.
- [**find_relations**](find_relations.md) – Return the stated relations that fit the given parts. Nothing is ranked.
- [**group_of**](group_of.md) – Return the visible group of one id. A malformed id has none.
- [**name_key**](name_key.md) – Return the words of a text, each between two spaces.
- [**other_names**](other_names.md) – Return every member name of a group except the shown one.
- [**read_endpoints**](read_endpoints.md) – Return the named ends that are in scope, by stored entity id.
- [**read_members**](read_members.md) – Return the entities in scope by id, or only those with the given ids.
- [**read_relations**](read_relations.md) – Return every relation that a current passage in scope states, by id.
- [**relation_view_texts**](relation_view_texts.md) – Return the texts of a relation, by the list that compares them.
- [**relations_by_id**](relations_by_id.md) – Return the visible relation of each id. Both ids of a mirrored one give it.
- [**stored_properties**](stored_properties.md) – Return the schema properties of a group besides its description.
- [**without_mirrors**](without_mirrors.md) – Return the relations with one record for each that is stored once each way.

**Attributes:**

- [**EndReader**](EndReader.md) –
