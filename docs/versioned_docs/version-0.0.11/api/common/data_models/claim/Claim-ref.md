---
title: agrag.common.data_models.claim.Claim
sidebar_label: Claim
---

# `agrag.common.data_models.claim.Claim` \{#agrag-common-data_models-claim-Claim}

Bases: <code>BaseModel</code>

One claim of one chunk version, linked to the entities it names.

A claim belongs to the chunk that states it, and it is visible exactly when
that chunk is. Claims of different chunks are never merged, and claims take
no part in entity resolution.

**Attributes:**

- [**id**](#agrag-common-data_models-claim-Claim-id) (<code>UUID</code>) – The claim id, derived from every field below except the embedding.
- [**chunk_id**](#agrag-common-data_models-claim-Claim-chunk_id) (<code>UUID</code>) – The id of the chunk that states the claim.
- [**document_node_id**](#agrag-common-data_models-claim-Claim-document_node_id) (<code>UUID</code>) – The id of the chunk's document.
- [**text**](#agrag-common-data_models-claim-Claim-text) (<code>str</code>) – The claim as the extractor worded it.
- [**polarity**](#agrag-common-data_models-claim-Claim-polarity) (<code>[ClaimPolarity](../extraction/ClaimPolarity.md)</code>) – Whether the claim is affirmed or negated.
- [**modality**](#agrag-common-data_models-claim-Claim-modality) (<code>[ClaimModality](../extraction/ClaimModality.md)</code>) – How the passage presents the claim.
- [**span_starts**](#agrag-common-data_models-claim-Claim-span_starts) (<code>list\[int\]</code>) – The start offset in the chunk text of each cited sentence.
- [**span_ends**](#agrag-common-data_models-claim-Claim-span_ends) (<code>list\[int\]</code>) – The end offset in the chunk text of each cited sentence.
- [**about_ids**](#agrag-common-data_models-claim-Claim-about_ids) (<code>list\[UUID\]</code>) – The ids of the entities the claim is about, sorted. The graph
  stores them as `CLAIM_ABOUT` edges, so a claim read from its node
  alone has none.
- [**holder_id**](#agrag-common-data_models-claim-Claim-holder_id) (<code>UUID | None</code>) – The id of the entity that says, believes, plans or attempts
  the claim, or None. Stored on the edge like `about_ids`.
- [**embedding**](#agrag-common-data_models-claim-Claim-embedding) (<code>list\[float\] | None</code>) – The claim's vector when the graph stores it, else None.

**Functions:**

- [**from_extracted**](#agrag-common-data_models-claim-Claim-from_extracted) – Return the stored claim of an extracted one, or None.
- [**relation_records**](#agrag-common-data_models-claim-Claim-relation_records) – Return the ownership edge and one entity edge per linked entity.
- [**to_node_record**](#agrag-common-data_models-claim-Claim-to_node_record) – Return the node record that stores this claim.

## `about_ids` \{#agrag-common-data_models-claim-Claim-about_ids}

```python
about_ids: list[UUID] = Field(default_factory=list)
```

## `chunk_id` \{#agrag-common-data_models-claim-Claim-chunk_id}

```python
chunk_id: UUID
```

## `document_node_id` \{#agrag-common-data_models-claim-Claim-document_node_id}

```python
document_node_id: UUID
```

## `embedding` \{#agrag-common-data_models-claim-Claim-embedding}

```python
embedding: list[float] | None = Field(default=None, repr=False)
```

## `from_extracted` \{#agrag-common-data_models-claim-Claim-from_extracted}

```python
from_extracted(claim:ExtractedClaim, *, document_node_id:UUID, entity_ids:Mapping[int, UUID]) -> Claim | None
```

Return the stored claim of an extracted one, or None.

**Parameters:**

- **claim** (<code>[ExtractedClaim](../extraction/ExtractedClaim.md)</code>) – The extracted claim. Its indexes point into the batch's
  mentions.
- **document_node_id** (<code>UUID</code>) – The id of the document of the claim's chunk.
- **entity_ids** (<code>Mapping\[int, UUID\]</code>) – The entity id each mention index resolved to.

**Returns:**

- <code>Claim | None</code> – The claim, or None when any mention it names, including its holder,
- <code>Claim | None</code> – resolved to no entity. A claim is never kept with fewer links than
- <code>Claim | None</code> – it was extracted with.

## `holder_id` \{#agrag-common-data_models-claim-Claim-holder_id}

```python
holder_id: UUID | None = None
```

## `id` \{#agrag-common-data_models-claim-Claim-id}

```python
id: UUID
```

## `modality` \{#agrag-common-data_models-claim-Claim-modality}

```python
modality: ClaimModality
```

## `polarity` \{#agrag-common-data_models-claim-Claim-polarity}

```python
polarity: ClaimPolarity
```

## `relation_records` \{#agrag-common-data_models-claim-Claim-relation_records}

```python
relation_records() -> list[RelationRecord]
```

Return the ownership edge and one entity edge per linked entity.

An entity that the claim is about and that also holds it gets one edge
with both flags set, so two roles never compete for one edge id.

## `span_ends` \{#agrag-common-data_models-claim-Claim-span_ends}

```python
span_ends: list[int]
```

## `span_starts` \{#agrag-common-data_models-claim-Claim-span_starts}

```python
span_starts: list[int]
```

## `spans` \{#agrag-common-data_models-claim-Claim-spans}

```python
spans: list[tuple[int, int]]
```

Return the cited sentence offsets in the chunk text, in order.

## `text` \{#agrag-common-data_models-claim-Claim-text}

```python
text: str
```

## `to_node_record` \{#agrag-common-data_models-claim-Claim-to_node_record}

```python
to_node_record() -> NodeRecord
```

Return the node record that stores this claim.
