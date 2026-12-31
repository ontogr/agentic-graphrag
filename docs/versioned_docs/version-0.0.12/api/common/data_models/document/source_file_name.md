---
title: agrag.common.data_models.document.source_file_name
sidebar_label: source_file_name
---

# `agrag.common.data_models.document.source_file_name` \{#agrag-common-data_models-document-source_file_name}

```python
source_file_name(uri:str) -> str
```

Extract a file name from a local path or source URL.

**Parameters:**

- **uri** (<code>str</code>) – The source location with either path separator.

**Returns:**

- <code>str</code> – The base name without URL parameters or fragments, or an empty string.
