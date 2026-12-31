---
title: agrag.common.data_models.claim.ClaimParticipant
sidebar_label: ClaimParticipant
---

# `agrag.common.data_models.claim.ClaimParticipant` \{#agrag-common-data_models-claim-ClaimParticipant}

Bases: <code>BaseModel</code>

An entity that a claim links. A holder is not a participant by itself.

**Attributes:**

- [**stored_id**](#agrag-common-data_models-claim-ClaimParticipant-stored_id) (<code>str</code>) – The entity the claim is stored on.
- [**entity_id**](#agrag-common-data_models-claim-ClaimParticipant-entity_id) (<code>str</code>) – The id that shows the matched group of that entity.
- [**name**](#agrag-common-data_models-claim-ClaimParticipant-name) (<code>str</code>) – The name the group is shown by.
- [**label**](#agrag-common-data_models-claim-ClaimParticipant-label) (<code>str</code>) – The effective schema type.
- [**roles**](#agrag-common-data_models-claim-ClaimParticipant-roles) (<code>list\[Literal['about', 'holder']\]</code>) – `about` when the claim is about it, `holder` when it says,
  believes, plans or attempts the claim.

## `entity_id` \{#agrag-common-data_models-claim-ClaimParticipant-entity_id}

```python
entity_id: str
```

## `label` \{#agrag-common-data_models-claim-ClaimParticipant-label}

```python
label: str
```

## `name` \{#agrag-common-data_models-claim-ClaimParticipant-name}

```python
name: str
```

## `roles` \{#agrag-common-data_models-claim-ClaimParticipant-roles}

```python
roles: list[Literal['about', 'holder']]
```

## `stored_id` \{#agrag-common-data_models-claim-ClaimParticipant-stored_id}

```python
stored_id: str
```
