---
title: agrag.common.data_models.mcp_job.McpJob
sidebar_label: McpJob
---

# `agrag.common.data_models.mcp_job.McpJob` \{#agrag-common-data_models-mcp_job-McpJob}

Bases: <code>BaseModel</code>

Durable state of one long-running MCP operation.

**Attributes:**

- [**cancellation_requested**](#agrag-common-data_models-mcp_job-McpJob-cancellation_requested) (<code>bool</code>) –
- [**document_keys**](#agrag-common-data_models-mcp_job-McpJob-document_keys) (<code>list\[str\]</code>) –
- [**error**](#agrag-common-data_models-mcp_job-McpJob-error) (<code>str | None</code>) –
- [**job_id**](#agrag-common-data_models-mcp_job-McpJob-job_id) (<code>str</code>) –
- [**kind**](#agrag-common-data_models-mcp_job-McpJob-kind) (<code>str</code>) –
- [**lease_expires_at_ms**](#agrag-common-data_models-mcp_job-McpJob-lease_expires_at_ms) (<code>int</code>) –
- [**model_config**](#agrag-common-data_models-mcp_job-McpJob-model_config) –
- [**progress**](#agrag-common-data_models-mcp_job-McpJob-progress) (<code>str</code>) –
- [**result**](#agrag-common-data_models-mcp_job-McpJob-result) (<code>dict\[str, Any\] | None</code>) –
- [**state**](#agrag-common-data_models-mcp_job-McpJob-state) (<code>[McpJobState](McpJobState.md)</code>) –

## `cancellation_requested` \{#agrag-common-data_models-mcp_job-McpJob-cancellation_requested}

```python
cancellation_requested: bool = False
```

## `document_keys` \{#agrag-common-data_models-mcp_job-McpJob-document_keys}

```python
document_keys: list[str]
```

## `error` \{#agrag-common-data_models-mcp_job-McpJob-error}

```python
error: str | None = None
```

## `job_id` \{#agrag-common-data_models-mcp_job-McpJob-job_id}

```python
job_id: str
```

## `kind` \{#agrag-common-data_models-mcp_job-McpJob-kind}

```python
kind: str
```

## `lease_expires_at_ms` \{#agrag-common-data_models-mcp_job-McpJob-lease_expires_at_ms}

```python
lease_expires_at_ms: int = Field(default=0, ge=0)
```

## `model_config` \{#agrag-common-data_models-mcp_job-McpJob-model_config}

```python
model_config = ConfigDict(frozen=True)
```

## `progress` \{#agrag-common-data_models-mcp_job-McpJob-progress}

```python
progress: str = ''
```

## `result` \{#agrag-common-data_models-mcp_job-McpJob-result}

```python
result: dict[str, Any] | None = None
```

## `state` \{#agrag-common-data_models-mcp_job-McpJob-state}

```python
state: McpJobState
```
