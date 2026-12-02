---
title: agrag.common.project_settings.load_project_settings
sidebar_label: load_project_settings
---

# `agrag.common.project_settings.load_project_settings` \{#agrag-common-project_settings-load_project_settings}

```python
load_project_settings(graph_dir:Path) -> ProjectSettings
```

Read `config.toml` from a graph folder.

**Parameters:**

- **graph_dir** (<code>Path</code>) – The resolved graph folder.

**Returns:**

- <code>[ProjectSettings](ProjectSettings.md)</code> – The file's values. Every value is unset when the file does not exist.

**Raises:**

- <code>TOMLDecodeError</code> – The file is not valid TOML.
- <code>ValidationError</code> – The file has an unknown table or key, or a value
  of the wrong type or outside its allowed choices.
