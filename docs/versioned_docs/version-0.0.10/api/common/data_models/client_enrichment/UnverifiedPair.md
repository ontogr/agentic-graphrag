---
title: agrag.common.data_models.client_enrichment.UnverifiedPair
sidebar_label: UnverifiedPair
---

# `agrag.common.data_models.client_enrichment.UnverifiedPair` \{#agrag-common-data_models-client_enrichment-UnverifiedPair}

Bases: <code>BaseModel</code>

An entity pair resolution left undecided, stored for client review.

**Attributes:**

- [**comparator**](#agrag-common-data_models-client_enrichment-UnverifiedPair-comparator) (<code>str</code>) –
- [**created_at**](#agrag-common-data_models-client_enrichment-UnverifiedPair-created_at) (<code>datetime</code>) –
- [**entity_a_id**](#agrag-common-data_models-client_enrichment-UnverifiedPair-entity_a_id) (<code>UUID</code>) –
- [**entity_b_id**](#agrag-common-data_models-client_enrichment-UnverifiedPair-entity_b_id) (<code>UUID</code>) –
- [**similarity**](#agrag-common-data_models-client_enrichment-UnverifiedPair-similarity) (<code>float</code>) –

## `comparator` \{#agrag-common-data_models-client_enrichment-UnverifiedPair-comparator}

```python
comparator: str = 'EmbeddingCosine'
```

## `created_at` \{#agrag-common-data_models-client_enrichment-UnverifiedPair-created_at}

```python
created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
```

## `entity_a_id` \{#agrag-common-data_models-client_enrichment-UnverifiedPair-entity_a_id}

```python
entity_a_id: UUID
```

## `entity_b_id` \{#agrag-common-data_models-client_enrichment-UnverifiedPair-entity_b_id}

```python
entity_b_id: UUID
```

## `similarity` \{#agrag-common-data_models-client_enrichment-UnverifiedPair-similarity}

```python
similarity: float
```
