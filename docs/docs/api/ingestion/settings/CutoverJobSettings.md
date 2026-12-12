---
title: agrag.ingestion.settings.CutoverJobSettings
sidebar_label: CutoverJobSettings
---

# `agrag.ingestion.settings.CutoverJobSettings` \{#agrag-ingestion-settings-CutoverJobSettings}

Bases: <code>BaseSettings</code>

Configuration for the Cutover Job crash-recovery machine.

**Attributes:**

- [**lease_ttl_seconds**](#agrag-ingestion-settings-CutoverJobSettings-lease_ttl_seconds) (<code>int</code>) – How long a worker lease stays valid before another
  worker can take it. Env: CUTOVER_JOB_LEASE_TTL_SECONDS.
- [**document_run_backoff_seconds**](#agrag-ingestion-settings-CutoverJobSettings-document_run_backoff_seconds) (<code>float</code>) – The wait before the second attempt to
  resume a document run in one call. Each later attempt waits twice
  as long. Env: CUTOVER_JOB_DOCUMENT_RUN_BACKOFF_SECONDS.
- [**derived_facts**](#agrag-ingestion-settings-CutoverJobSettings-derived_facts) (<code>[DerivedFactsSettings](../../common/data_models/derived_facts/DerivedFactsSettings.md)</code>) – Rule file settings for post-cutover recomputation.

Env prefix: `CUTOVER_JOB_`.

## `derived_facts` \{#agrag-ingestion-settings-CutoverJobSettings-derived_facts}

```python
derived_facts: DerivedFactsSettings = Field(default_factory=DerivedFactsSettings)
```

## `document_run_backoff_seconds` \{#agrag-ingestion-settings-CutoverJobSettings-document_run_backoff_seconds}

```python
document_run_backoff_seconds: float = Field(default=2.0, ge=0)
```

## `lease_ttl_seconds` \{#agrag-ingestion-settings-CutoverJobSettings-lease_ttl_seconds}

```python
lease_ttl_seconds: int = Field(default=60, gt=0)
```

## `model_config` \{#agrag-ingestion-settings-CutoverJobSettings-model_config}

```python
model_config = SettingsConfigDict(env_prefix='CUTOVER_JOB_', env_file='.env', extra='ignore', hide_input_in_errors=True)
```
