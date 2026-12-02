---
title: agrag.common.project_settings.resolve_extraction_settings
sidebar_label: resolve_extraction_settings
---

# `agrag.common.project_settings.resolve_extraction_settings` \{#agrag-common-project_settings-resolve_extraction_settings}

```python
resolve_extraction_settings(project:ProjectSettings, explicit:ExtractionSettings | None = None) -> ExtractionSettings
```

Combine explicit settings, the project file and the session.

**Parameters:**

- **project** (<code>[ProjectSettings](ProjectSettings.md)</code>) – The values read from the project file.
- **explicit** (<code>[ExtractionSettings](../../ingestion/settings/ExtractionSettings.md) | None</code>) – Settings the caller built. Fields it sets win over the file.

**Returns:**

- <code>[ExtractionSettings](../../ingestion/settings/ExtractionSettings.md)</code> – The settings for the graph.

**Raises:**

- <code>[ProjectSettingsConflictError](ProjectSettingsConflictError.md)</code> – A session value differs from the file.
