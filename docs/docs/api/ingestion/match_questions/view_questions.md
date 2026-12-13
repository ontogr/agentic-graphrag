---
title: agrag.ingestion.match_questions.view_questions
sidebar_label: view_questions
---

# `agrag.ingestion.match_questions.view_questions` \{#agrag-ingestion-match_questions-view_questions}

```python
view_questions(graph_store:GraphStore | GraphStoreTransaction, questions:Sequence[MatchQuestion], *, schema:GraphSchema) -> list[QuestionView]
```

Build what a model or client sees for each question.

Candidates are numbered from 1, most similar first. A candidate that no
longer exists is left out, and so is a question with no entity or candidate.

**Parameters:**

- **graph_store** (<code>[GraphStore](../../graphdb/base/GraphStore.md) | [GraphStoreTransaction](../../graphdb/base/GraphStoreTransaction.md)</code>) – Where the entities live.
- **questions** (<code>Sequence\[[MatchQuestion](../../common/data_models/match_question/MatchQuestion.md)\]</code>) – The questions to show.
- **schema** (<code>[GraphSchema](../../common/data_models/graph_schema/GraphSchema.md)</code>) – Names the type each entity is shown as.

**Returns:**

- <code>list\[[QuestionView](QuestionView.md)\]</code> – The views, in the order of `questions`.
