---
title: agrag.common.data_models.derived_facts.DerivedFact
sidebar_label: DerivedFact
---

# `agrag.common.data_models.derived_facts.DerivedFact` \{#agrag-common-data_models-derived_facts-DerivedFact}

Bases: <code>BaseModel</code>

A relationship inferred from source relationship premises.

**Attributes:**

- [**source_id**](#agrag-common-data_models-derived_facts-DerivedFact-source_id) (<code>str</code>) – Identifier of the derived relationship's source entity.
- [**target_id**](#agrag-common-data_models-derived_facts-DerivedFact-target_id) (<code>str</code>) – Identifier of the derived relationship's target entity.
- [**relation_type**](#agrag-common-data_models-derived_facts-DerivedFact-relation_type) (<code>str</code>) – Type of the derived relationship.
- [**rule_id**](#agrag-common-data_models-derived_facts-DerivedFact-rule_id) (<code>str</code>) – Identifier of the rule that produced the relationship.
- [**premises**](#agrag-common-data_models-derived_facts-DerivedFact-premises) (<code>list\[[RelationPremise](RelationPremise.md)\]</code>) – Ordered proof steps, including any joins between matched entities.

## `model_config` \{#agrag-common-data_models-derived_facts-DerivedFact-model_config}

```python
model_config = ConfigDict(frozen=True)
```

## `premises` \{#agrag-common-data_models-derived_facts-DerivedFact-premises}

```python
premises: list[RelationPremise]
```

## `relation_type` \{#agrag-common-data_models-derived_facts-DerivedFact-relation_type}

```python
relation_type: str
```

## `rule_id` \{#agrag-common-data_models-derived_facts-DerivedFact-rule_id}

```python
rule_id: str
```

## `source_id` \{#agrag-common-data_models-derived_facts-DerivedFact-source_id}

```python
source_id: str
```

## `target_id` \{#agrag-common-data_models-derived_facts-DerivedFact-target_id}

```python
target_id: str
```
