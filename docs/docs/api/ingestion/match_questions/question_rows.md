---
title: agrag.ingestion.match_questions.question_rows
sidebar_label: question_rows
---

# `agrag.ingestion.match_questions.question_rows` \{#agrag-ingestion-match_questions-question_rows}

```python
question_rows(view:QuestionView, chosen:Sequence[int] | None) -> list[dict[str, object]]
```

Return the rows that store one question.

**Parameters:**

- **view** (<code>[QuestionView](QuestionView.md)</code>) – The question and its input.
- **chosen** (<code>Sequence\[int\] | None</code>) – The chosen list numbers, or None while the question is pending.
