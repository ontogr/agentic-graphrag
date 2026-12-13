---
title: agrag.common.data_models.derived_facts.DerivedRuleCount
sidebar_label: DerivedRuleCount
---

# `agrag.common.data_models.derived_facts.DerivedRuleCount` \{#agrag-common-data_models-derived_facts-DerivedRuleCount}

Bases: <code>BaseModel</code>

Counts of derived edges and skipped cycle entities for one rule.

**Attributes:**

- [**rule_id**](#agrag-common-data_models-derived_facts-DerivedRuleCount-rule_id) (<code>str</code>) – Identifier of the rule evaluated.
- [**edges_added**](#agrag-common-data_models-derived_facts-DerivedRuleCount-edges_added) (<code>int</code>) – Number of derived relationships produced by the rule.
- [**cycles_skipped**](#agrag-common-data_models-derived_facts-DerivedRuleCount-cycles_skipped) (<code>int</code>) – Number of entities skipped because they belong to a
  cycle. A matched group counts once.

## `cycles_skipped` \{#agrag-common-data_models-derived_facts-DerivedRuleCount-cycles_skipped}

```python
cycles_skipped: int = Field(ge=0)
```

## `edges_added` \{#agrag-common-data_models-derived_facts-DerivedRuleCount-edges_added}

```python
edges_added: int = Field(ge=0)
```

## `model_config` \{#agrag-common-data_models-derived_facts-DerivedRuleCount-model_config}

```python
model_config = ConfigDict(frozen=True)
```

## `rule_id` \{#agrag-common-data_models-derived_facts-DerivedRuleCount-rule_id}

```python
rule_id: str
```
