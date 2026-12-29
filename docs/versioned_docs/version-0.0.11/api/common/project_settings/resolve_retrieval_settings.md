---
title: agrag.common.project_settings.resolve_retrieval_settings
sidebar_label: resolve_retrieval_settings
---

# `agrag.common.project_settings.resolve_retrieval_settings` \{#agrag-common-project_settings-resolve_retrieval_settings}

```python
resolve_retrieval_settings(project:ProjectSettings, explicit:RetrievalSettings | None = None) -> RetrievalSettings
```

Combine explicit retrieval settings, the project file and the session.

**Parameters:**

- **project** (<code>[ProjectSettings](ProjectSettings.md)</code>) – The values read from the project file.
- **explicit** (<code>[RetrievalSettings](../../retrieval/settings/RetrievalSettings.md) | None</code>) – Settings the caller built. Fields it sets win over the file.

**Returns:**

- <code>[RetrievalSettings](../../retrieval/settings/RetrievalSettings.md)</code> – The retrieval and reranker settings.

**Raises:**

- <code>[ProjectSettingsConflictError](ProjectSettingsConflictError.md)</code> – A session value differs from the file.
