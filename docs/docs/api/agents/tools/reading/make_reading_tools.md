---
title: agrag.agents.tools.reading.make_reading_tools
sidebar_label: make_reading_tools
---

# `agrag.agents.tools.reading.make_reading_tools` \{#agrag-agents-tools-reading-make_reading_tools}

```python
make_reading_tools(graph_store:GraphStore, embedder:Embedder, *, document_scope:frozenset[str], run_state:RunState, history:ConversationHistory | None = None, task_name:str | None = None, timeout:float, retrieval_settings:RetrievalSettings, reranker:Reranker | None = None, vector_store:VectorStore | None = None) -> tuple[list[BaseTool], EvidenceReader]
```

Return the reading tools of one run, and the reader that answers them.

The run state receives the documents that replies show, the original text that
`agrag_open` delivers whole, and whether a read failed or a part was not read.

**Parameters:**

- **graph_store** (<code>[GraphStore](../../../graphdb/base/GraphStore.md)</code>) – The graph store to read.
- **embedder** (<code>[Embedder](../../../embedding/base/Embedder.md)</code>) – Embeds questions and relation texts.
- **document_scope** (<code>frozenset\[str\]</code>) – Keys of the documents that the run may read.
- **run_state** (<code>[RunState](../../middleware/RunState.md)</code>) – The run that keeps the documents and text its replies show.
- **history** (<code>[ConversationHistory](../../../history/tasks/ConversationHistory.md) | None</code>) – Optional history that notes the evidence ids of each open call on
  the task.
- **task_name** (<code>str | None</code>) – The task that receives the notes. None writes no notes.
- **timeout** (<code>float</code>) – The timeout of each read of the graph, in seconds.
- **retrieval_settings** (<code>[RetrievalSettings](../../../retrieval/settings/RetrievalSettings.md)</code>) – Settings of the passage and theme searches.
- **reranker** (<code>[Reranker](../../../evidence/rerank/Reranker.md) | None</code>) – Optional reranker of the passage search.
- **vector_store** (<code>[VectorStore](../../../vectordb/base/VectorStore.md) | None</code>) – Optional external vector store of the searches.

**Returns:**

- <code>list\[BaseTool\]</code> – The six reading tools and the reader that they share. The reader gives the
- <code>[EvidenceReader](../../../evidence/reader/EvidenceReader.md)</code> – guide and schema for the system prompt.
