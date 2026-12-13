---
title: agrag.common.data_models.derived_facts.RelationPremise
sidebar_label: RelationPremise
---

# `agrag.common.data_models.derived_facts.RelationPremise` \{#agrag-common-data_models-derived_facts-RelationPremise}

Bases: <code>BaseModel</code>

A step used to prove a derived fact.

A step is a source relationship, or a `RESOLVED_AS` join between two
matched entities where two source relationships meet on different ones.

**Attributes:**

- [**source_id**](#agrag-common-data_models-derived_facts-RelationPremise-source_id) (<code>str</code>) – Identifier of the source entity.
- [**relation_type**](#agrag-common-data_models-derived_facts-RelationPremise-relation_type) (<code>str</code>) – Relationship type between the entities.
- [**target_id**](#agrag-common-data_models-derived_facts-RelationPremise-target_id) (<code>str</code>) – Identifier of the target entity.

## `model_config` \{#agrag-common-data_models-derived_facts-RelationPremise-model_config}

```python
model_config = ConfigDict(frozen=True)
```

## `relation_type` \{#agrag-common-data_models-derived_facts-RelationPremise-relation_type}

```python
relation_type: str = Field(min_length=1)
```

## `source_id` \{#agrag-common-data_models-derived_facts-RelationPremise-source_id}

```python
source_id: str = Field(min_length=1)
```

## `target_id` \{#agrag-common-data_models-derived_facts-RelationPremise-target_id}

```python
target_id: str = Field(min_length=1)
```
