---
title: agrag.common.data_models.mcp_waiting_work.McpWaitingWork
sidebar_label: McpWaitingWork
---

# `agrag.common.data_models.mcp_waiting_work.McpWaitingWork` \{#agrag-common-data_models-mcp_waiting_work-McpWaitingWork}

Bases: <code>BaseModel</code>

Work and the session identity that authorized it.

**Attributes:**

- [**agent_id**](#agrag-common-data_models-mcp_waiting_work-McpWaitingWork-agent_id) (<code>str</code>) –
- [**model_config**](#agrag-common-data_models-mcp_waiting_work-McpWaitingWork-model_config) –
- [**operation**](#agrag-common-data_models-mcp_waiting_work-McpWaitingWork-operation) (<code>Annotated\[[McpAddSnapshot](McpAddSnapshot.md) | [McpFileSnapshot](McpFileSnapshot.md) | [McpSchemaAddition](McpSchemaAddition.md), Field(discriminator=kind)\]</code>) –
- [**project_id**](#agrag-common-data_models-mcp_waiting_work-McpWaitingWork-project_id) (<code>str</code>) –
- [**scope**](#agrag-common-data_models-mcp_waiting_work-McpWaitingWork-scope) (<code>list\[str\]</code>) –
- [**session_id**](#agrag-common-data_models-mcp_waiting_work-McpWaitingWork-session_id) (<code>str | None</code>) –

## `agent_id` \{#agrag-common-data_models-mcp_waiting_work-McpWaitingWork-agent_id}

```python
agent_id: str
```

## `model_config` \{#agrag-common-data_models-mcp_waiting_work-McpWaitingWork-model_config}

```python
model_config = ConfigDict(hide_input_in_errors=True)
```

## `operation` \{#agrag-common-data_models-mcp_waiting_work-McpWaitingWork-operation}

```python
operation: Annotated[McpAddSnapshot | McpFileSnapshot | McpSchemaAddition, Field(discriminator=kind)]
```

## `project_id` \{#agrag-common-data_models-mcp_waiting_work-McpWaitingWork-project_id}

```python
project_id: str
```

## `scope` \{#agrag-common-data_models-mcp_waiting_work-McpWaitingWork-scope}

```python
scope: list[str]
```

## `session_id` \{#agrag-common-data_models-mcp_waiting_work-McpWaitingWork-session_id}

```python
session_id: str | None
```
