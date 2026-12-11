---
title: agrag.common.data_models.derived_facts.DerivedRule
sidebar_label: DerivedRule
---

# `agrag.common.data_models.derived_facts.DerivedRule` \{#agrag-common-data_models-derived_facts-DerivedRule}

Bases: <code>BaseModel</code>

A transitive or supersession rule loaded from YAML.

**Attributes:**

- [**id**](#agrag-common-data_models-derived_facts-DerivedRule-id) (<code>str</code>) – Unique, nonempty rule name.
- [**kind**](#agrag-common-data_models-derived_facts-DerivedRule-kind) (<code>Literal['transitive', 'supersession']</code>) – Rule operation, either `transitive` or `supersession`.
- [**relation**](#agrag-common-data_models-derived_facts-DerivedRule-relation) (<code>str</code>) – Source relationship type evaluated by the rule.
- [**max_hops**](#agrag-common-data_models-derived_facts-DerivedRule-max_hops) (<code>int | None</code>) – Maximum source-edge path length for transitive rules.

## `id` \{#agrag-common-data_models-derived_facts-DerivedRule-id}

```python
id: str = Field(min_length=1)
```

## `kind` \{#agrag-common-data_models-derived_facts-DerivedRule-kind}

```python
kind: Literal['transitive', 'supersession']
```

## `max_hops` \{#agrag-common-data_models-derived_facts-DerivedRule-max_hops}

```python
max_hops: int | None = Field(default=None, ge=1)
```

## `model_config` \{#agrag-common-data_models-derived_facts-DerivedRule-model_config}

```python
model_config = ConfigDict(frozen=True, extra='forbid')
```

## `relation` \{#agrag-common-data_models-derived_facts-DerivedRule-relation}

```python
relation: str = Field(min_length=1)
```
