---
title: agrag.common.data_models.extraction_reply.ReplyClaim
sidebar_label: ReplyClaim
---

# `agrag.common.data_models.extraction_reply.ReplyClaim` \{#agrag-common-data_models-extraction_reply-ReplyClaim}

Bases: <code>BaseModel</code>

One claim a model reported, before its sentences and refs are checked.

**Attributes:**

- [**text**](#agrag-common-data_models-extraction_reply-ReplyClaim-text) (<code>str</code>) – The claim as the model worded it, or "" when it gave none.
- [**sentences**](#agrag-common-data_models-extraction_reply-ReplyClaim-sentences) (<code>list\[int\]</code>) – The 1-based numbers of the passage sentences the model cited.
  A number outside the passage refuses the claim.
- [**about**](#agrag-common-data_models-extraction_reply-ReplyClaim-about) (<code>list\[str\]</code>) – The refs of the entities the claim is about. A blank ref refuses
  the claim.
- [**holder**](#agrag-common-data_models-extraction_reply-ReplyClaim-holder) (<code>str | None</code>) – The ref of the entity that says, believes, plans or attempts the
  claim, "" when there is none, or None when it was not text.
- [**polarity**](#agrag-common-data_models-extraction_reply-ReplyClaim-polarity) (<code>str | None</code>) – The polarity the model gave, "" when absent, or None when it
  was not text.
- [**modality**](#agrag-common-data_models-extraction_reply-ReplyClaim-modality) (<code>str | None</code>) – The modality the model gave, "" when absent, or None when it
  was not text.

## `about` \{#agrag-common-data_models-extraction_reply-ReplyClaim-about}

```python
about: list[str] = Field(default_factory=list)
```

## `holder` \{#agrag-common-data_models-extraction_reply-ReplyClaim-holder}

```python
holder: str | None = ''
```

## `modality` \{#agrag-common-data_models-extraction_reply-ReplyClaim-modality}

```python
modality: str | None = ''
```

## `polarity` \{#agrag-common-data_models-extraction_reply-ReplyClaim-polarity}

```python
polarity: str | None = ''
```

## `sentences` \{#agrag-common-data_models-extraction_reply-ReplyClaim-sentences}

```python
sentences: list[int] = Field(default_factory=list)
```

## `text` \{#agrag-common-data_models-extraction_reply-ReplyClaim-text}

```python
text: str = ''
```
