---
title: agrag.common.project_settings.ProjectSettings
sidebar_label: ProjectSettings
---

# `agrag.common.project_settings.ProjectSettings` \{#agrag-common-project_settings-ProjectSettings}

Bases: <code>BaseModel</code>

Values read from a project settings file. A missing key keeps its default.

**Attributes:**

- [**extraction**](#agrag-common-project_settings-ProjectSettings-extraction) (<code>\_ExtractionSection</code>) – The `[extraction]` table.
- [**embedding**](#agrag-common-project_settings-ProjectSettings-embedding) (<code>\_EmbeddingSection</code>) – The `[embedding]` table.
- [**retrieval**](#agrag-common-project_settings-ProjectSettings-retrieval) (<code>\_RetrievalSection</code>) – The `[retrieval]` table.

## `embedding` \{#agrag-common-project_settings-ProjectSettings-embedding}

```python
embedding: _EmbeddingSection = _EmbeddingSection()
```

## `extraction` \{#agrag-common-project_settings-ProjectSettings-extraction}

```python
extraction: _ExtractionSection = _ExtractionSection()
```

## `model_config` \{#agrag-common-project_settings-ProjectSettings-model_config}

```python
model_config = ConfigDict(extra='forbid', frozen=True)
```

## `retrieval` \{#agrag-common-project_settings-ProjectSettings-retrieval}

```python
retrieval: _RetrievalSection = _RetrievalSection()
```
