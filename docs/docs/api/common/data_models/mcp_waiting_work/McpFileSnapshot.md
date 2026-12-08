---
title: agrag.common.data_models.mcp_waiting_work.McpFileSnapshot
sidebar_label: McpFileSnapshot
---

# `agrag.common.data_models.mcp_waiting_work.McpFileSnapshot` \{#agrag-common-data_models-mcp_waiting_work-McpFileSnapshot}

Bases: <code>BaseModel</code>

The checked bytes of a file, independent of the client's files.

**Attributes:**

- [**data**](#agrag-common-data_models-mcp_waiting_work-McpFileSnapshot-data) (<code>bytes</code>) –
- [**document_key**](#agrag-common-data_models-mcp_waiting_work-McpFileSnapshot-document_key) (<code>str</code>) –
- [**kind**](#agrag-common-data_models-mcp_waiting_work-McpFileSnapshot-kind) (<code>Literal['add_file']</code>) –
- [**model_config**](#agrag-common-data_models-mcp_waiting_work-McpFileSnapshot-model_config) –

## `data` \{#agrag-common-data_models-mcp_waiting_work-McpFileSnapshot-data}

```python
data: bytes
```

## `document_key` \{#agrag-common-data_models-mcp_waiting_work-McpFileSnapshot-document_key}

```python
document_key: str
```

## `kind` \{#agrag-common-data_models-mcp_waiting_work-McpFileSnapshot-kind}

```python
kind: Literal['add_file'] = 'add_file'
```

## `model_config` \{#agrag-common-data_models-mcp_waiting_work-McpFileSnapshot-model_config}

```python
model_config = ConfigDict(ser_json_bytes='base64', val_json_bytes='base64')
```
