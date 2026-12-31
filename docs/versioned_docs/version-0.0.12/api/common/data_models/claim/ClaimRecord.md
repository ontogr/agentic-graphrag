---
title: agrag.common.data_models.claim.ClaimRecord
sidebar_label: ClaimRecord
---

# `agrag.common.data_models.claim.ClaimRecord` \{#agrag-common-data_models-claim-ClaimRecord}

Bases: <code>BaseModel</code>

One visible claim, with the passage that states it.

**Attributes:**

- [**claim_id**](#agrag-common-data_models-claim-ClaimRecord-claim_id) (<code>str</code>) – The id of the claim.
- [**text**](#agrag-common-data_models-claim-ClaimRecord-text) (<code>str</code>) – The claim as the extractor worded it.
- [**polarity**](#agrag-common-data_models-claim-ClaimRecord-polarity) (<code>[ClaimPolarity](../extraction/ClaimPolarity.md)</code>) – Whether the claim is affirmed or negated.
- [**modality**](#agrag-common-data_models-claim-ClaimRecord-modality) (<code>[ClaimModality](../extraction/ClaimModality.md)</code>) – How the passage presents the claim.
- [**document_key**](#agrag-common-data_models-claim-ClaimRecord-document_key) (<code>str</code>) – The key of the document that states the claim.
- [**version_id**](#agrag-common-data_models-claim-ClaimRecord-version_id) (<code>str | None</code>) – The id of the document version that states it, or None when the
  graph stores none.
- [**title**](#agrag-common-data_models-claim-ClaimRecord-title) (<code>str</code>) – The title of that document.
- [**chunk_evidence_id**](#agrag-common-data_models-claim-ClaimRecord-chunk_evidence_id) (<code>str</code>) – The evidence id of the whole passage that owns the claim.
- [**sources**](#agrag-common-data_models-claim-ClaimRecord-sources) (<code>list\[[ClaimSource](ClaimSource.md)\]</code>) – The fetchable source runs of the cited sentences.
- [**entity_ids**](#agrag-common-data_models-claim-ClaimRecord-entity_ids) (<code>list\[str\]</code>) – The ids of the visible entities the claim is about, sorted.
- [**holder_id**](#agrag-common-data_models-claim-ClaimRecord-holder_id) (<code>str | None</code>) – The id of the entity that holds the claim, or None when the claim
  has no holder that is visible.
- [**participants**](#agrag-common-data_models-claim-ClaimRecord-participants) (<code>list\[[ClaimParticipant](ClaimParticipant.md)\]</code>) – The same entities and holder with their names, by stored id.

## `chunk_evidence_id` \{#agrag-common-data_models-claim-ClaimRecord-chunk_evidence_id}

```python
chunk_evidence_id: str
```

## `claim_id` \{#agrag-common-data_models-claim-ClaimRecord-claim_id}

```python
claim_id: str
```

## `document_key` \{#agrag-common-data_models-claim-ClaimRecord-document_key}

```python
document_key: str
```

## `entity_ids` \{#agrag-common-data_models-claim-ClaimRecord-entity_ids}

```python
entity_ids: list[str]
```

## `holder_id` \{#agrag-common-data_models-claim-ClaimRecord-holder_id}

```python
holder_id: str | None
```

## `modality` \{#agrag-common-data_models-claim-ClaimRecord-modality}

```python
modality: ClaimModality
```

## `participants` \{#agrag-common-data_models-claim-ClaimRecord-participants}

```python
participants: list[ClaimParticipant] = Field(default_factory=list)
```

## `polarity` \{#agrag-common-data_models-claim-ClaimRecord-polarity}

```python
polarity: ClaimPolarity
```

## `sources` \{#agrag-common-data_models-claim-ClaimRecord-sources}

```python
sources: list[ClaimSource]
```

## `text` \{#agrag-common-data_models-claim-ClaimRecord-text}

```python
text: str
```

## `title` \{#agrag-common-data_models-claim-ClaimRecord-title}

```python
title: str
```

## `version_id` \{#agrag-common-data_models-claim-ClaimRecord-version_id}

```python
version_id: str | None = None
```
