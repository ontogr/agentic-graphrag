---
title: agrag.ingestion.client_work.descriptions.DescriptionResult
sidebar_label: DescriptionResult
---

# `agrag.ingestion.client_work.descriptions.DescriptionResult` \{#agrag-ingestion-client_work-descriptions-DescriptionResult}

Bases: <code>BaseModel</code>

A client summary of one entity's distinct source descriptions.

**Attributes:**

- [**description**](#agrag-ingestion-client_work-descriptions-DescriptionResult-description) (<code>str</code>) –
- [**model_config**](#agrag-ingestion-client_work-descriptions-DescriptionResult-model_config) –

## `description` \{#agrag-ingestion-client_work-descriptions-DescriptionResult-description}

```python
description: str = Field(min_length=1, max_length=2000)
```

## `model_config` \{#agrag-ingestion-client_work-descriptions-DescriptionResult-model_config}

```python
model_config = ConfigDict(extra='forbid')
```
