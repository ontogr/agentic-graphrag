---
title: agrag.common.data_models.document.SourceName
sidebar_label: SourceName
---

# `agrag.common.data_models.document.SourceName` \{#agrag-common-data_models-document-SourceName}

Bases: <code>NamedTuple</code>

The source of a passage, as identified by the document loader.

**Attributes:**

- [**title**](#agrag-common-data_models-document-SourceName-title) (<code>str | None</code>) – The document title without the inline placeholder.
- [**file_name**](#agrag-common-data_models-document-SourceName-file_name) (<code>str | None</code>) – The file name without its directory, for single-document files.

**Functions:**

- [**prompt_text**](#agrag-common-data_models-document-SourceName-prompt_text) – Format the source name for the extraction prompt.

## `file_name` \{#agrag-common-data_models-document-SourceName-file_name}

```python
file_name: str | None
```

## `prompt_text` \{#agrag-common-data_models-document-SourceName-prompt_text}

```python
prompt_text() -> str
```

Format the source name for the extraction prompt.

**Returns:**

- <code>str</code> – The title and file name on separate labelled lines. Missing fields
- <code>str</code> – and a file name identical to the title are omitted. If both fields
- <code>str</code> – are absent, the result is an empty string.

## `title` \{#agrag-common-data_models-document-SourceName-title}

```python
title: str | None
```
