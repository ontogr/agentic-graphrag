---
title: agrag.common.data_models.extraction.ExtractedClaim
sidebar_label: ExtractedClaim
---

# `agrag.common.data_models.extraction.ExtractedClaim` \{#agrag-common-data_models-extraction-ExtractedClaim}

Bases: <code>BaseModel</code>

One claim stated by one Chunk, tied to its sentences and entity mentions.

A claim is a short standalone statement. It is not a graph node, and it refers
to the entities of its ExtractionResult by index.

**Attributes:**

- [**chunk_id**](#agrag-common-data_models-extraction-ExtractedClaim-chunk_id) (<code>UUID</code>) – The id of the Chunk this claim came from.
- [**text**](#agrag-common-data_models-extraction-ExtractedClaim-text) (<code>str</code>) – The claim as the extractor worded it.
- [**about_indexes**](#agrag-common-data_models-extraction-ExtractedClaim-about_indexes) (<code>list\[int\]</code>) – Indices into ExtractionResult.entities of the entities the
  claim is about. At least one, sorted ascending, without duplicates.
- [**holder_index**](#agrag-common-data_models-extraction-ExtractedClaim-holder_index) (<code>int | None</code>) – Index of the entity that says, believes, plans or attempts
  the claim, or `None` when no entity holds it.
- [**polarity**](#agrag-common-data_models-extraction-ExtractedClaim-polarity) (<code>[ClaimPolarity](ClaimPolarity.md)</code>) – Whether the claim is affirmed or negated.
- [**modality**](#agrag-common-data_models-extraction-ExtractedClaim-modality) (<code>[ClaimModality](ClaimModality.md)</code>) – How the passage presents the claim.
- [**spans**](#agrag-common-data_models-extraction-ExtractedClaim-spans) (<code>list\[tuple\[int, int\]\]</code>) – `(start, end)` character offsets in the chunk text of the
  sentences the claim cites. At least one, sorted ascending, without
  overlap. Each start is >= 0 and each end is greater than its start.

## `about_indexes` \{#agrag-common-data_models-extraction-ExtractedClaim-about_indexes}

```python
about_indexes: list[int]
```

## `chunk_id` \{#agrag-common-data_models-extraction-ExtractedClaim-chunk_id}

```python
chunk_id: UUID
```

## `holder_index` \{#agrag-common-data_models-extraction-ExtractedClaim-holder_index}

```python
holder_index: int | None = None
```

## `modality` \{#agrag-common-data_models-extraction-ExtractedClaim-modality}

```python
modality: ClaimModality = 'asserted'
```

## `polarity` \{#agrag-common-data_models-extraction-ExtractedClaim-polarity}

```python
polarity: ClaimPolarity = 'affirmed'
```

## `spans` \{#agrag-common-data_models-extraction-ExtractedClaim-spans}

```python
spans: list[tuple[int, int]]
```

## `text` \{#agrag-common-data_models-extraction-ExtractedClaim-text}

```python
text: str
```
