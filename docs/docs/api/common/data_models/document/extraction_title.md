---
title: agrag.common.data_models.document.extraction_title
sidebar_label: extraction_title
---

# `agrag.common.data_models.document.extraction_title` \{#agrag-common-data_models-document-extraction_title}

```python
extraction_title(title:str | None) -> str | None
```

Prepare the source document title for the extraction prompt.

Collapse whitespace and replace runs of three or more hyphens with one
hyphen so the title cannot insert a prompt delimiter.

**Parameters:**

- **title** (<code>str | None</code>) – The stored document title, if available.

**Returns:**

- <code>str | None</code> – The title on one line, or `None` for a missing, blank or `inline` title.
