---
title: agrag.common.data_models.expansion.ConnectionKind
sidebar_label: ConnectionKind
---

# `agrag.common.data_models.expansion.ConnectionKind` \{#agrag-common-data_models-expansion-ConnectionKind}

Bases: <code>StrEnum</code>

What joins two records. A kind has the same name seen from either side.

**Attributes:**

- [**ASSERTION**](#agrag-common-data_models-expansion-ConnectionKind-ASSERTION) – Entity and entity. A passage states a relation between them.
- [**ENDPOINT**](#agrag-common-data_models-expansion-ConnectionKind-ENDPOINT) – Relation and entity. The entity is one end of the relation.
- [**PARTICIPANT**](#agrag-common-data_models-expansion-ConnectionKind-PARTICIPANT) – Claim and entity. The claim is about the entity.
- [**HOLDER**](#agrag-common-data_models-expansion-ConnectionKind-HOLDER) – Claim and entity. The entity says, believes, plans or attempts the
  claim. It need not have seen what the claim describes.
- [**MENTION**](#agrag-common-data_models-expansion-ConnectionKind-MENTION) – Passage and entity. The passage names the entity.
- [**MEMBER**](#agrag-common-data_models-expansion-ConnectionKind-MEMBER) – Entity and stored entity. Resolution joined them into one.
- [**SUPPORT**](#agrag-common-data_models-expansion-ConnectionKind-SUPPORT) – Passage and relation. The passage states the relation.
- [**CLAIM**](#agrag-common-data_models-expansion-ConnectionKind-CLAIM) – Passage and claim. The passage makes the claim.
- [**DOCUMENT**](#agrag-common-data_models-expansion-ConnectionKind-DOCUMENT) – Passage and document. The passage is part of it.
- [**PREVIOUS**](#agrag-common-data_models-expansion-ConnectionKind-PREVIOUS) – Passage and the passage before it in the same document version.
- [**NEXT**](#agrag-common-data_models-expansion-ConnectionKind-NEXT) – Passage and the passage after it in the same document version.

## `ASSERTION` \{#agrag-common-data_models-expansion-ConnectionKind-ASSERTION}

```python
ASSERTION = 'assertion'
```

## `CLAIM` \{#agrag-common-data_models-expansion-ConnectionKind-CLAIM}

```python
CLAIM = 'claim'
```

## `DOCUMENT` \{#agrag-common-data_models-expansion-ConnectionKind-DOCUMENT}

```python
DOCUMENT = 'document'
```

## `ENDPOINT` \{#agrag-common-data_models-expansion-ConnectionKind-ENDPOINT}

```python
ENDPOINT = 'endpoint'
```

## `HOLDER` \{#agrag-common-data_models-expansion-ConnectionKind-HOLDER}

```python
HOLDER = 'holder'
```

## `MEMBER` \{#agrag-common-data_models-expansion-ConnectionKind-MEMBER}

```python
MEMBER = 'member'
```

## `MENTION` \{#agrag-common-data_models-expansion-ConnectionKind-MENTION}

```python
MENTION = 'mention'
```

## `NEXT` \{#agrag-common-data_models-expansion-ConnectionKind-NEXT}

```python
NEXT = 'next'
```

## `PARTICIPANT` \{#agrag-common-data_models-expansion-ConnectionKind-PARTICIPANT}

```python
PARTICIPANT = 'participant'
```

## `PREVIOUS` \{#agrag-common-data_models-expansion-ConnectionKind-PREVIOUS}

```python
PREVIOUS = 'previous'
```

## `SUPPORT` \{#agrag-common-data_models-expansion-ConnectionKind-SUPPORT}

```python
SUPPORT = 'support'
```
