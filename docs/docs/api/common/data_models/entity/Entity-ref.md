---
title: agrag.common.data_models.entity.Entity
sidebar_label: Entity
---

# `agrag.common.data_models.entity.Entity` \{#agrag-common-data_models-entity-Entity}

Bases: <code>[DataPoint](../data_point/DataPoint.md)</code>

A permanent graph node for one name in one passage, never destroyed.

Each Entity is one raw record: one name, in one passage. Same-name
entities from different passages are never joined on write. Matches
persist as MATCHES edges with a derived ResolvedEntity instead, so both
raw records and their relationships survive resolution.

**Attributes:**

- [**label**](#agrag-common-data_models-entity-Entity-label) (<code>str</code>) – The EntityType label this entity was resolved as.
- [**name**](#agrag-common-data_models-entity-Entity-name) (<code>str</code>) – The canonical resolved surface form. It is field-resolved the
  same way any property is, but it stays as its own field rather
  than inside properties, since every entity has one regardless of
  EntityType.properties schema. It is what gets embedded
  (embedding_text).
- [**properties**](#agrag-common-data_models-entity-Entity-properties) (<code>dict\[str, object\]</code>) – Field-resolved property values, keyed by the schema
  declared property names (for example "dosage" or "description",
  whatever EntityType.properties for this label declares). Never
  holds name.
- [**embedding**](#agrag-common-data_models-entity-Entity-embedding) (<code>list\[float\] | None</code>) – The entity's dense vector, once populated by the storage
  stage. None before that point.
- [**merge_count**](#agrag-common-data_models-entity-Entity-merge_count) (<code>int</code>) – The total number of source mentions this entity's data
  was assembled from. Starts at 1.
- [**source_chunk_ids**](#agrag-common-data_models-entity-Entity-source_chunk_ids) (<code>list\[UUID\]</code>) – Ids of every Chunk a mention contributing to this
  entity's data came from. Each also backs one MENTIONED_IN edge
  from that Chunk to this Entity.
- [**occurrence**](#agrag-common-data_models-entity-Entity-occurrence) (<code>int</code>) – Which entity of this label and name in its reply this is.
  The first is 1, so its raw key has no suffix.
- [**extracted_aliases**](#agrag-common-data_models-entity-Entity-extracted_aliases) (<code>list\[str\]</code>) – Other names the passage gives this entity, as the
  extraction found them in the passage. Not part of the schema.
- [**extraction_id**](#agrag-common-data_models-entity-Entity-extraction_id) (<code>str | None</code>) – The id of the extraction reply this entity came from,
  or None when it did not come from a reply.

**Functions:**

- [**to_node_record**](#agrag-common-data_models-entity-Entity-to_node_record) – Return this entity as a GraphStore write record.

## `created_at` \{#agrag-common-data_models-entity-Entity-created_at}

```python
created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
```

## `embedding` \{#agrag-common-data_models-entity-Entity-embedding}

```python
embedding: list[float] | None = None
```

## `embedding_text` \{#agrag-common-data_models-entity-Entity-embedding_text}

```python
embedding_text: str
```

Return the text this entity's embedding is computed from.

Name alone, or name plus a "description" property when the schema
declares one. Decided once, here, so every embedding call site
(resolution's future embedding tier, storage-stage population,
Graph.consolidate()) embeds the same text for the same entity.

## `extracted_aliases` \{#agrag-common-data_models-entity-Entity-extracted_aliases}

```python
extracted_aliases: list[str] = Field(default_factory=list)
```

## `extraction_id` \{#agrag-common-data_models-entity-Entity-extraction_id}

```python
extraction_id: str | None = None
```

## `id` \{#agrag-common-data_models-entity-Entity-id}

```python
id: UUID
```

## `label` \{#agrag-common-data_models-entity-Entity-label}

```python
label: str
```

## `merge_count` \{#agrag-common-data_models-entity-Entity-merge_count}

```python
merge_count: int = 1
```

## `merge_key` \{#agrag-common-data_models-entity-Entity-merge_key}

```python
merge_key: str
```

Return this entity's exact-match lookup key.

The key is built by `raw_entity_key` from the label, the normalized
name and the first passage of the entity. A derived value, not stored
redundantly anywhere else on this model.

## `metadata` \{#agrag-common-data_models-entity-Entity-metadata}

```python
metadata: dict[str, Any] = Field(default_factory=dict)
```

## `name` \{#agrag-common-data_models-entity-Entity-name}

```python
name: str
```

## `occurrence` \{#agrag-common-data_models-entity-Entity-occurrence}

```python
occurrence: int = 1
```

## `properties` \{#agrag-common-data_models-entity-Entity-properties}

```python
properties: dict[str, object] = Field(default_factory=dict)
```

## `source_chunk_ids` \{#agrag-common-data_models-entity-Entity-source_chunk_ids}

```python
source_chunk_ids: list[UUID] = Field(default_factory=list)
```

## `to_node_record` \{#agrag-common-data_models-entity-Entity-to_node_record}

```python
to_node_record(*, ancestor_labels:Sequence[str] = ()) -> NodeRecord
```

Return this entity as a GraphStore write record.

Name, merge_key, name_key, merge_count, occurrence, source_chunk_ids,
extracted_aliases and alias_keys are flattened into properties as plain
JSON-safe values. GraphStore has no reason to know these fields are
special.

**Parameters:**

- **ancestor_labels** (<code>Sequence\[str\]</code>) – Labels of this entity's parent types, nearest
  first. They follow the entity's own label, so a query on a
  parent label also finds the node. Empty for a root type.

**Returns:**

- <code>[NodeRecord](../graph_record/NodeRecord.md)</code> – A NodeRecord whose labels are the entity's own label followed by
- <code>[NodeRecord](../graph_record/NodeRecord.md)</code> – `ancestor_labels`.
