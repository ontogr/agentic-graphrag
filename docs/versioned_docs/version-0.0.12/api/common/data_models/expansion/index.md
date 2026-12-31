---
title: agrag.common.data_models.expansion
sidebar_label: expansion
---

# `agrag.common.data_models.expansion` \{#agrag-common-data_models-expansion}

Models for the immediate connections of one entity, relation, claim or passage.

A connection joins the record that was asked about to one other record. Nothing
is followed any further, and nothing is inferred: two records that share a
passage or an entity are not connected by that alone. No model here holds the
text of a passage. Fetch its id to read it.

**Classes:**

- [**ClaimRef**](ClaimRef.md) – A claim. It is what a passage says, and not a fact by itself.
- [**Connection**](Connection.md) – One link between the expanded record and another.
- [**ConnectionKind**](ConnectionKind.md) – What joins two records. A kind has the same name seen from either side.
- [**Direction**](Direction.md) – Which asserted relations of an entity to return. Symmetric ones always are.
- [**DocumentRef**](DocumentRef.md) – One version of a document. It cannot be expanded.
- [**EntityRef**](EntityRef.md) – An entity.
- [**Expansion**](Expansion-ref.md) – The immediate connections of one record, one complete list for each kind.
- [**PassageRef**](PassageRef.md) – A passage, without its text.
- [**RecordKey**](RecordKey.md) – The address of a record. Any record of an expansion can be expanded in turn.
- [**RecordKind**](RecordKind.md) – The kinds of record that a connection can join.
- [**RelationshipRef**](RelationshipRef.md) – A stated relation. Relations that repeat a fact keep their own ids.
- [**SourceRef**](SourceRef.md) – Where a passage states a connection.

**Attributes:**

- [**RecordRef**](RecordRef.md) –
