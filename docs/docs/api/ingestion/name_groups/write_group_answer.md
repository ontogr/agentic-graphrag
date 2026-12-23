---
title: agrag.ingestion.name_groups.write_group_answer
sidebar_label: write_group_answer
---

# `agrag.ingestion.name_groups.write_group_answer` \{#agrag-ingestion-name_groups-write_group_answer}

```python
write_group_answer(graph_store:GraphStore, question:GroupQuestion, answer:GroupAnswer, *, version:str, comparator:str, schema:GraphSchema, embedder:Embedder, vector_sync:VectorSync | None = None) -> bool
```

Join the groups of an answer, completely or not at all.

Everything is checked under the match lock before the first write. Different
groups of one name are kept apart. Groups of a question about similar names
are not, because the entities can share a name that nobody could place.

**Parameters:**

- **graph_store** (<code>[GraphStore](../../graphdb/base/GraphStore.md)</code>) – Where the mentions live.
- **question** (<code>[GroupQuestion](GroupQuestion.md)</code>) – The answered question.
- **answer** (<code>[GroupAnswer](../../common/data_models/match_question/GroupAnswer.md)</code>) – A valid answer to it.
- **version** (<code>str</code>) – The content version the answer was given for.
- **comparator** (<code>str</code>) – Stored on each match as what decided it.
- **schema** (<code>[GraphSchema](../../common/data_models/graph_schema/GraphSchema.md)</code>) – Active schema, used to rebuild the joined entities.
- **embedder** (<code>[Embedder](../../embedding/base/Embedder.md)</code>) – Embeds the rebuilt entities.
- **vector_sync** (<code>[VectorSync](../vector_sync/VectorSync.md) | None</code>) – Synchronizes external vectors when set.

**Returns:**

- <code>bool</code> – False when one of the joins is not allowed. Nothing is written then.

**Raises:**

- <code>\_QuestionChangedError</code> – The entities changed since `version`.
