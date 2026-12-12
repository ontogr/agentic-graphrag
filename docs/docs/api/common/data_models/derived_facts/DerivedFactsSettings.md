---
title: agrag.common.data_models.derived_facts.DerivedFactsSettings
sidebar_label: DerivedFactsSettings
---

# `agrag.common.data_models.derived_facts.DerivedFactsSettings` \{#agrag-common-data_models-derived_facts-DerivedFactsSettings}

Bases: <code>BaseSettings</code>

Settings for the optional derived facts rules file.

**Attributes:**

- [**rules_file**](#agrag-common-data_models-derived_facts-DerivedFactsSettings-rules_file) (<code>Path | None</code>) – YAML rules file path. Env: `DERIVED_FACTS_RULES_FILE`.

## `model_config` \{#agrag-common-data_models-derived_facts-DerivedFactsSettings-model_config}

```python
model_config = SettingsConfigDict(env_prefix='DERIVED_FACTS_', env_file='.env', extra='ignore', hide_input_in_errors=True)
```

## `rules_file` \{#agrag-common-data_models-derived_facts-DerivedFactsSettings-rules_file}

```python
rules_file: Path | None = None
```
