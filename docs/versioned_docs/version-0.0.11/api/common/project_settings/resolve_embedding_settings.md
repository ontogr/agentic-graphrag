---
title: agrag.common.project_settings.resolve_embedding_settings
sidebar_label: resolve_embedding_settings
---

# `agrag.common.project_settings.resolve_embedding_settings` \{#agrag-common-project_settings-resolve_embedding_settings}

```python
resolve_embedding_settings(project:ProjectSettings, explicit:EmbeddingSettings | None = None) -> EmbeddingSettings
```

Combine explicit embedder settings, the project file and the session.

**Parameters:**

- **project** (<code>[ProjectSettings](ProjectSettings.md)</code>) – The values read from the project file.
- **explicit** (<code>[EmbeddingSettings](../../embedding/settings/EmbeddingSettings.md) | None</code>) – Settings the caller built. Fields it sets win over the file.

**Returns:**

- <code>[EmbeddingSettings](../../embedding/settings/EmbeddingSettings.md)</code> – The embedder settings.

**Raises:**

- <code>[ProjectSettingsConflictError](ProjectSettingsConflictError.md)</code> – A session value differs from the file.
