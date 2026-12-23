---
title: agrag.common.data_models.extraction.ExtractionResult
sidebar_label: ExtractionResult
---

# `agrag.common.data_models.extraction.ExtractionResult` \{#agrag-common-data_models-extraction-ExtractionResult}

Bases: <code>BaseModel</code>

The entities, relations and claims one Extractor call found in one Chunk.

**Attributes:**

- [**entities**](#agrag-common-data_models-extraction-ExtractionResult-entities) (<code>list\[[ExtractedEntity](ExtractedEntity.md)\]</code>) – The mentions found, in extraction order.
- [**relations**](#agrag-common-data_models-extraction-ExtractionResult-relations) (<code>list\[[ExtractedRelation](ExtractedRelation.md)\]</code>) – The relation mentions found, referencing entities by index.
- [**claims**](#agrag-common-data_models-extraction-ExtractionResult-claims) (<code>list\[[ExtractedClaim](ExtractedClaim.md)\]</code>) – The claims found, referencing entities by index.
- [**extractor_name**](#agrag-common-data_models-extraction-ExtractionResult-extractor_name) (<code>str</code>) – Which Extractor produced this result. Set by the
  Extractor itself. Useful for provenance when the pipeline mixes
  extractors.
- [**needs_properties**](#agrag-common-data_models-extraction-ExtractionResult-needs_properties) (<code>bool</code>) – Whether a kept entity has a type that declares
  properties. An extractor that cannot fill property values sets it
  so that a stronger extractor can read the chunk again.
- [**dropped**](#agrag-common-data_models-extraction-ExtractionResult-dropped) (<code>list\[[DroppedCount](../dropped/DroppedCount.md)\]</code>) – Items removed by the extractor or the schema check, counted by
  kind, label and reason.

## `claims` \{#agrag-common-data_models-extraction-ExtractionResult-claims}

```python
claims: list[ExtractedClaim] = Field(default_factory=list)
```

## `dropped` \{#agrag-common-data_models-extraction-ExtractionResult-dropped}

```python
dropped: list[DroppedCount] = Field(default_factory=list)
```

## `entities` \{#agrag-common-data_models-extraction-ExtractionResult-entities}

```python
entities: list[ExtractedEntity]
```

## `extractor_name` \{#agrag-common-data_models-extraction-ExtractionResult-extractor_name}

```python
extractor_name: str
```

## `needs_properties` \{#agrag-common-data_models-extraction-ExtractionResult-needs_properties}

```python
needs_properties: bool = False
```

## `relations` \{#agrag-common-data_models-extraction-ExtractionResult-relations}

```python
relations: list[ExtractedRelation]
```
