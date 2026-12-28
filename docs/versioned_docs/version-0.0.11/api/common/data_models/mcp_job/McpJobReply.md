---
title: agrag.common.data_models.mcp_job.McpJobReply
sidebar_label: McpJobReply
---

# `agrag.common.data_models.mcp_job.McpJobReply` \{#agrag-common-data_models-mcp_job-McpJobReply}

Bases: <code>[McpJob](McpJob.md)</code>

A job as a tool reply, with the embedding state and the runs it names.

**Attributes:**

- [**embedding**](#agrag-common-data_models-mcp_job-McpJobReply-embedding) (<code>[OwnerReadinessState](../owner_readiness/OwnerReadinessState.md)</code>) – The embedding readiness of the owner that serves the job.
- [**runs**](#agrag-common-data_models-mcp_job-McpJobReply-runs) (<code>list\[[DocumentRunStatus](../document_run/DocumentRunStatus.md)\]</code>) – The run of each document the job names that has one, including
  runs that are complete, so their chunk counts are readable.

## `cancellation_requested` \{#agrag-common-data_models-mcp_job-McpJobReply-cancellation_requested}

```python
cancellation_requested: bool = False
```

## `document_keys` \{#agrag-common-data_models-mcp_job-McpJobReply-document_keys}

```python
document_keys: list[str]
```

## `embedding` \{#agrag-common-data_models-mcp_job-McpJobReply-embedding}

```python
embedding: OwnerReadinessState
```

## `error` \{#agrag-common-data_models-mcp_job-McpJobReply-error}

```python
error: str | None = None
```

## `job_id` \{#agrag-common-data_models-mcp_job-McpJobReply-job_id}

```python
job_id: str
```

## `kind` \{#agrag-common-data_models-mcp_job-McpJobReply-kind}

```python
kind: str
```

## `lease_expires_at_ms` \{#agrag-common-data_models-mcp_job-McpJobReply-lease_expires_at_ms}

```python
lease_expires_at_ms: int = Field(default=0, ge=0)
```

## `model_config` \{#agrag-common-data_models-mcp_job-McpJobReply-model_config}

```python
model_config = ConfigDict(frozen=True)
```

## `progress` \{#agrag-common-data_models-mcp_job-McpJobReply-progress}

```python
progress: str = ''
```

## `result` \{#agrag-common-data_models-mcp_job-McpJobReply-result}

```python
result: dict[str, Any] | None = None
```

## `runs` \{#agrag-common-data_models-mcp_job-McpJobReply-runs}

```python
runs: list[DocumentRunStatus] = Field(default_factory=list)
```

## `state` \{#agrag-common-data_models-mcp_job-McpJobReply-state}

```python
state: McpJobState
```
