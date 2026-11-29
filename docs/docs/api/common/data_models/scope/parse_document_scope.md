---
title: agrag.common.data_models.scope.parse_document_scope
sidebar_label: parse_document_scope
---

# `agrag.common.data_models.scope.parse_document_scope` \{#agrag-common-data_models-scope-parse_document_scope}

```python
parse_document_scope(entries:Iterable[str]) -> DocumentScope
```

Parse scope entries into a document scope.

Entries are trimmed. Blank entries are ignored. `*` selects all documents,
an entry ending in `/` is a folder prefix, and any other entry is an exact
document key.

**Parameters:**

- **entries** (<code>Iterable\[str\]</code>) – Scope entries as configured by the caller.

**Returns:**

- <code>[DocumentScope](DocumentScope.md)</code> – The parsed scope.

**Raises:**

- <code>ValueError</code> – No entry remains after blanks are ignored.
