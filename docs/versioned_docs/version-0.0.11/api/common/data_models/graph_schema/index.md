---
title: agrag.common.data_models.graph_schema
sidebar_label: graph_schema
---

# `agrag.common.data_models.graph_schema` \{#agrag-common-data_models-graph_schema}

The GraphSchema contract: entity and relation types extraction validates against.

**Classes:**

- [**Cardinality**](Cardinality.md) – Declared limits on distinct endpoints of one relation, across its patterns.
- [**EntityType**](EntityType.md) – One kind of entity a schema recognizes.
- [**GraphSchema**](GraphSchema.md) – A versioned contract of entity and relation types.
- [**PropertySpec**](PropertySpec.md) – The declaration of one property on an entity type.
- [**RelationType**](RelationType.md) – One kind of relation a schema recognizes.
- [**SchemaTypeDescription**](SchemaTypeDescription.md) – A declared entity type's name and description, as prompts receive it.

**Attributes:**

- [**PropertyType**](PropertyType.md) – The value types an entity property can declare.
- [**RESERVED_ENTITY_LABELS**](RESERVED_ENTITY_LABELS.md) –
- [**RESERVED_RELATION_TYPES**](RESERVED_RELATION_TYPES.md) –
- [**UNVERIFIED_MATCH**](UNVERIFIED_MATCH.md) – Relationship type holding a match pair a client has yet to verify.
