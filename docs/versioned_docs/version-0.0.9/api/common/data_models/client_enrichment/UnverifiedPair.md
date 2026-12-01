---
title: agrag.common.data_models.client_enrichment.UnverifiedPair
sidebar_label: UnverifiedPair
---

# `agrag.common.data_models.client_enrichment.UnverifiedPair` \{#agrag-common-data_models-client_enrichment-UnverifiedPair}

Bases: <code>BaseModel</code>

An entity pair resolution left undecided, stored for client review.

**Attributes:**

- [**a_id**](#agrag-common-data_models-client_enrichment-UnverifiedPair-a_id) (<code>UUID</code>) –
- [**b_id**](#agrag-common-data_models-client_enrichment-UnverifiedPair-b_id) (<code>UUID</code>) –
- [**comparator**](#agrag-common-data_models-client_enrichment-UnverifiedPair-comparator) (<code>str</code>) –
- [**created_at**](#agrag-common-data_models-client_enrichment-UnverifiedPair-created_at) (<code>datetime</code>) –
- [**similarity**](#agrag-common-data_models-client_enrichment-UnverifiedPair-similarity) (<code>float</code>) –

## `a_id` \{#agrag-common-data_models-client_enrichment-UnverifiedPair-a_id}

```python
a_id: UUID
```

## `b_id` \{#agrag-common-data_models-client_enrichment-UnverifiedPair-b_id}

```python
b_id: UUID
```

## `comparator` \{#agrag-common-data_models-client_enrichment-UnverifiedPair-comparator}

```python
comparator: str = 'EmbeddingCosine'
```

## `created_at` \{#agrag-common-data_models-client_enrichment-UnverifiedPair-created_at}

```python
created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
```

## `similarity` \{#agrag-common-data_models-client_enrichment-UnverifiedPair-similarity}

```python
similarity: float
```
