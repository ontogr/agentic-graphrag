---
title: agrag.schema.formats.result.ImportedDescription
sidebar_label: ImportedDescription
---

# `agrag.schema.formats.result.ImportedDescription` \{#agrag-schema-formats-result-ImportedDescription}

```python
ImportedDescription(element:str, source:Literal['comment', 'definition'], description:str) -> None
```

One description taken from an ontology annotation.

**Attributes:**

- [**element**](#agrag-schema-formats-result-ImportedDescription-element) (<code>str</code>) – The class, property or relation the description belongs to.
- [**source**](#agrag-schema-formats-result-ImportedDescription-source) (<code>Literal['comment', 'definition']</code>) – The annotation used, `comment` or `definition`.
- [**description**](#agrag-schema-formats-result-ImportedDescription-description) (<code>str</code>) – The cleaned text stored in the schema.

## `description` \{#agrag-schema-formats-result-ImportedDescription-description}

```python
description: str
```

## `element` \{#agrag-schema-formats-result-ImportedDescription-element}

```python
element: str
```

## `source` \{#agrag-schema-formats-result-ImportedDescription-source}

```python
source: Literal['comment', 'definition']
```
