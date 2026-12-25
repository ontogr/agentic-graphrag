---
title: agrag.common.data_models.inspection.InspectedClaim
sidebar_label: InspectedClaim
---

# `agrag.common.data_models.inspection.InspectedClaim` \{#agrag-common-data_models-inspection-InspectedClaim}

Bases: <code>[ClaimRecord](../claim/ClaimRecord.md)</code>

One claim with the text of the sentences it cites.

**Attributes:**

- [**sentences**](#agrag-common-data_models-inspection-InspectedClaim-sentences) (<code>list\[[ClaimSentence](ClaimSentence.md)\]</code>) – The cited sentences. Same order and ids as `sources`.

## `chunk_evidence_id` \{#agrag-common-data_models-inspection-InspectedClaim-chunk_evidence_id}

```python
chunk_evidence_id: str
```

## `claim_id` \{#agrag-common-data_models-inspection-InspectedClaim-claim_id}

```python
claim_id: str
```

## `document_key` \{#agrag-common-data_models-inspection-InspectedClaim-document_key}

```python
document_key: str
```

## `entity_ids` \{#agrag-common-data_models-inspection-InspectedClaim-entity_ids}

```python
entity_ids: list[str]
```

## `holder_id` \{#agrag-common-data_models-inspection-InspectedClaim-holder_id}

```python
holder_id: str | None
```

## `modality` \{#agrag-common-data_models-inspection-InspectedClaim-modality}

```python
modality: ClaimModality
```

## `participants` \{#agrag-common-data_models-inspection-InspectedClaim-participants}

```python
participants: list[ClaimParticipant] = Field(default_factory=list)
```

## `polarity` \{#agrag-common-data_models-inspection-InspectedClaim-polarity}

```python
polarity: ClaimPolarity
```

## `sentences` \{#agrag-common-data_models-inspection-InspectedClaim-sentences}

```python
sentences: list[ClaimSentence]
```

## `sources` \{#agrag-common-data_models-inspection-InspectedClaim-sources}

```python
sources: list[ClaimSource]
```

## `text` \{#agrag-common-data_models-inspection-InspectedClaim-text}

```python
text: str
```

## `title` \{#agrag-common-data_models-inspection-InspectedClaim-title}

```python
title: str
```

## `version_id` \{#agrag-common-data_models-inspection-InspectedClaim-version_id}

```python
version_id: str | None = None
```
