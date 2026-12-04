---
title: agrag.graphdb.settings.RelateSettings
sidebar_label: RelateSettings
---

# `agrag.graphdb.settings.RelateSettings` \{#agrag-graphdb-settings-RelateSettings}

Bases: <code>BaseSettings</code>

Settings for an embedded Relate database.

**Attributes:**

- [**graph_dir**](#agrag-graphdb-settings-RelateSettings-graph_dir) (<code>Path | None</code>) – Project graph directory. None discovers it from the current
  directory. Env: `RELATE_GRAPH_DIR`.

## `graph_dir` \{#agrag-graphdb-settings-RelateSettings-graph_dir}

```python
graph_dir: Path | None = None
```

## `model_config` \{#agrag-graphdb-settings-RelateSettings-model_config}

```python
model_config = SettingsConfigDict(env_prefix='RELATE_', env_file='.env', extra='ignore', hide_input_in_errors=True)
```
