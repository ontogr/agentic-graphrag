---
title: agrag.common.data_models.client_work.ChunkLlmWork
sidebar_label: ChunkLlmWork
---

# `agrag.common.data_models.client_work.ChunkLlmWork` \{#agrag-common-data_models-client_work-ChunkLlmWork}

Bases: <code>BaseModel</code>

The language work recorded on one chunk.

The local result is stored while the item is pending. The validated reply
and its origin are stored once the item is applied. Both results are JSON
text so the graph stores them as plain properties.

**Attributes:**

- [**chunk_id**](#agrag-common-data_models-client_work-ChunkLlmWork-chunk_id) (<code>UUID | None</code>) – The chunk this work belongs to. It is not stored on the
  chunk node; the commit uses it to find the row to update.
- [**state**](#agrag-common-data_models-client_work-ChunkLlmWork-state) (<code>Literal['pending', 'applied']</code>) – `pending` while awaiting a client result, `applied` after
  one has been accepted.
- [**rank_group**](#agrag-common-data_models-client_work-ChunkLlmWork-rank_group) (<code>int | None</code>) – Ordering group from the escalation plan of the pending run.
- [**rank_score**](#agrag-common-data_models-client_work-ChunkLlmWork-rank_score) (<code>float | None</code>) – Weakest span score from that plan, or `None` when the
  chunk had no scored span.
- [**local_result**](#agrag-common-data_models-client_work-ChunkLlmWork-local_result) (<code>str | None</code>) – The local extraction result as JSON, stored while pending.
- [**client_result**](#agrag-common-data_models-client_work-ChunkLlmWork-client_result) (<code>str | None</code>) – The validated client result as JSON, stored when applied.
- [**client_model**](#agrag-common-data_models-client_work-ChunkLlmWork-client_model) (<code>str | None</code>) – Model name reported by the client that applied the result.
- [**client_prompt**](#agrag-common-data_models-client_work-ChunkLlmWork-client_prompt) (<code>str | None</code>) – Prompt identity of the client work item.

## `chunk_id` \{#agrag-common-data_models-client_work-ChunkLlmWork-chunk_id}

```python
chunk_id: UUID | None = None
```

## `client_model` \{#agrag-common-data_models-client_work-ChunkLlmWork-client_model}

```python
client_model: str | None = None
```

## `client_prompt` \{#agrag-common-data_models-client_work-ChunkLlmWork-client_prompt}

```python
client_prompt: str | None = None
```

## `client_result` \{#agrag-common-data_models-client_work-ChunkLlmWork-client_result}

```python
client_result: str | None = None
```

## `local_result` \{#agrag-common-data_models-client_work-ChunkLlmWork-local_result}

```python
local_result: str | None = None
```

## `rank_group` \{#agrag-common-data_models-client_work-ChunkLlmWork-rank_group}

```python
rank_group: int | None = None
```

## `rank_score` \{#agrag-common-data_models-client_work-ChunkLlmWork-rank_score}

```python
rank_score: float | None = None
```

## `state` \{#agrag-common-data_models-client_work-ChunkLlmWork-state}

```python
state: Literal['pending', 'applied'] = 'pending'
```
