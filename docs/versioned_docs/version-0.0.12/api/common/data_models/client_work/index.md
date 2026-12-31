---
title: agrag.common.data_models.client_work
sidebar_label: client_work
---

# `agrag.common.data_models.client_work` \{#agrag-common-data_models-client_work}

Models for LLM work an MCP client performs on the graph's behalf.

The graph runs only the local models in client mode. It records the work a
server-side LLM would have done as pending items, and a client returns results
through the MCP tools. The models here carry the instructions, schemas, inputs,
results and validation errors of that exchange.

**Classes:**

- [**ChunkLlmWork**](ChunkLlmWork.md) – The language work recorded on one chunk.
- [**PendingWorkBatch**](PendingWorkBatch.md) – One page of pending work of a single kind.
- [**PendingWorkItem**](PendingWorkItem.md) – One pending item and the input a client needs to complete it.
- [**PendingWorkKind**](PendingWorkKind.md) – The kinds of work a client model can perform.
- [**PostCommitFailure**](PostCommitFailure.md) – A failure after an accepted result was saved.
- [**SubmitOutcome**](SubmitOutcome.md) – The outcome of one submission.
- [**WorkResult**](WorkResult.md) – A client's result for one pending item.
- [**WorkResultError**](WorkResultError.md) – A correctable validation error for one submitted result.

**Attributes:**

- [**RESULT_ENVELOPE_INSTRUCTION**](RESULT_ENVELOPE_INSTRUCTION.md) –
