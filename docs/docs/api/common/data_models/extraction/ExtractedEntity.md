---
title: agrag.common.data_models.extraction.ExtractedEntity
sidebar_label: ExtractedEntity
---

# `agrag.common.data_models.extraction.ExtractedEntity` \{#agrag-common-data_models-extraction-ExtractedEntity}

Bases: <code>BaseModel</code>

One entity mention found in a single Chunk.

Not a graph node: this has no id and no canonical identity. Resolution decides
which ExtractedEntity mentions refer to the same real-world thing.

**Attributes:**

- [**chunk_id**](#agrag-common-data_models-extraction-ExtractedEntity-chunk_id) (<code>UUID</code>) – The id of the Chunk this mention came from.
- [**label**](#agrag-common-data_models-extraction-ExtractedEntity-label) (<code>str</code>) – The EntityType label this mention was extracted as.
- [**text**](#agrag-common-data_models-extraction-ExtractedEntity-text) (<code>str</code>) – The mention's surface text.
- [**char_start**](#agrag-common-data_models-extraction-ExtractedEntity-char_start) (<code>int | None</code>) – The start character offset within the chunk's text, or
  `None` when the mention comes from the title or file name.
- [**char_end**](#agrag-common-data_models-extraction-ExtractedEntity-char_end) (<code>int | None</code>) – The end character offset within the chunk's text, or
  `None` when the mention comes from the title or file name.
  The offsets of a mention never include the whitespace around its text.
- [**confidence**](#agrag-common-data_models-extraction-ExtractedEntity-confidence) (<code>float | None</code>) – The extractor's confidence in this mention, when the
  extractor reports one. The local extractor always sets it.
- [**properties**](#agrag-common-data_models-extraction-ExtractedEntity-properties) (<code>dict\[str, object\]</code>) – Property values this mention carries, keyed by property
  name. Empty for an extractor that only reports spans. The LLM
  extractor keeps only the keys that the schema declares for this
  mention's label.
- [**occurrence**](#agrag-common-data_models-extraction-ExtractedEntity-occurrence) (<code>int</code>) – Which entity of this label and name in the reply this is.
  The first is 1, and its raw key has no occurrence suffix.
- [**extracted_aliases**](#agrag-common-data_models-extraction-ExtractedEntity-extracted_aliases) (<code>list\[str\]</code>) – Other names the passage gives this mention, each
  found in the chunk text.
- [**extraction_id**](#agrag-common-data_models-extraction-ExtractedEntity-extraction_id) (<code>str | None</code>) – The id of the settled extraction of the passage this
  mention belongs to. A mention built outside an extraction gets an
  id derived from its passage alone.

## `char_end` \{#agrag-common-data_models-extraction-ExtractedEntity-char_end}

```python
char_end: int | None
```

## `char_start` \{#agrag-common-data_models-extraction-ExtractedEntity-char_start}

```python
char_start: int | None
```

## `chunk_id` \{#agrag-common-data_models-extraction-ExtractedEntity-chunk_id}

```python
chunk_id: UUID
```

## `confidence` \{#agrag-common-data_models-extraction-ExtractedEntity-confidence}

```python
confidence: float | None = None
```

## `extracted_aliases` \{#agrag-common-data_models-extraction-ExtractedEntity-extracted_aliases}

```python
extracted_aliases: list[str] = Field(default_factory=list)
```

## `extraction_id` \{#agrag-common-data_models-extraction-ExtractedEntity-extraction_id}

```python
extraction_id: str | None = None
```

## `label` \{#agrag-common-data_models-extraction-ExtractedEntity-label}

```python
label: str
```

## `occurrence` \{#agrag-common-data_models-extraction-ExtractedEntity-occurrence}

```python
occurrence: int = 1
```

## `properties` \{#agrag-common-data_models-extraction-ExtractedEntity-properties}

```python
properties: dict[str, object] = Field(default_factory=dict)
```

## `text` \{#agrag-common-data_models-extraction-ExtractedEntity-text}

```python
text: str
```
