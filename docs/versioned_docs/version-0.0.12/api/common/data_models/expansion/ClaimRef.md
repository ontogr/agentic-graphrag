---
title: agrag.common.data_models.expansion.ClaimRef
sidebar_label: ClaimRef
---

# `agrag.common.data_models.expansion.ClaimRef` \{#agrag-common-data_models-expansion-ClaimRef}

Bases: <code>\_Address</code>

A claim. It is what a passage says, and not a fact by itself.

**Attributes:**

- [**text**](#agrag-common-data_models-expansion-ClaimRef-text) (<code>str</code>) – The claim as the extractor worded it.
- [**polarity**](#agrag-common-data_models-expansion-ClaimRef-polarity) (<code>[ClaimPolarity](../extraction/ClaimPolarity.md)</code>) – Whether the claim is affirmed or negated.
- [**modality**](#agrag-common-data_models-expansion-ClaimRef-modality) (<code>[ClaimModality](../extraction/ClaimModality.md)</code>) – How the passage presents the claim.
- [**entity_ids**](#agrag-common-data_models-expansion-ClaimRef-entity_ids) (<code>list\[str\]</code>) – The stored ids of the visible entities it is about.
- [**holder_id**](#agrag-common-data_models-expansion-ClaimRef-holder_id) (<code>str | None</code>) – The stored id of the visible entity that holds it, or None.
- [**participants**](#agrag-common-data_models-expansion-ClaimRef-participants) (<code>list\[[ClaimParticipant](../claim/ClaimParticipant.md)\]</code>) – The same entities and holder with their names.

## `entity_ids` \{#agrag-common-data_models-expansion-ClaimRef-entity_ids}

```python
entity_ids: list[str]
```

## `holder_id` \{#agrag-common-data_models-expansion-ClaimRef-holder_id}

```python
holder_id: str | None
```

## `id` \{#agrag-common-data_models-expansion-ClaimRef-id}

```python
id: str
```

## `kind` \{#agrag-common-data_models-expansion-ClaimRef-kind}

```python
kind: Literal[RecordKind.CLAIM] = RecordKind.CLAIM
```

## `modality` \{#agrag-common-data_models-expansion-ClaimRef-modality}

```python
modality: ClaimModality
```

## `participants` \{#agrag-common-data_models-expansion-ClaimRef-participants}

```python
participants: list[ClaimParticipant] = Field(default_factory=list)
```

## `polarity` \{#agrag-common-data_models-expansion-ClaimRef-polarity}

```python
polarity: ClaimPolarity
```

## `stored_id` \{#agrag-common-data_models-expansion-ClaimRef-stored_id}

```python
stored_id: str | None = None
```

## `text` \{#agrag-common-data_models-expansion-ClaimRef-text}

```python
text: str
```
