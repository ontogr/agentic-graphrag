---
title: agrag.ingestion.match_questions
sidebar_label: match_questions
---

# `agrag.ingestion.match_questions` \{#agrag-ingestion-match_questions}

Show match questions, ask a server LLM, and store what was asked.

**Functions:**

- [**ask_llm**](ask_llm.md) – Ask the configured server LLM, several questions per call.
- [**ask_sort_mentions**](ask_sort_mentions.md) – Ask the configured server LLM to sort the mentions of each name question.
- [**build_cards**](build_cards.md) – Build the card that shows the group of each anchor.
- [**content_version**](content_version.md) – Return the version of a question's input, which covers all that is shown.
- [**question_rows**](question_rows.md) – Return the rows that store one question.
- [**save_questions**](save_questions.md) – Replace the stored edges of the rows' pairs.
- [**view_questions**](view_questions.md) – Build what a model or client sees for each question.

**Attributes:**

- [**DEFAULT_LLM_CONCURRENCY**](DEFAULT_LLM_CONCURRENCY.md) –
- [**QUESTIONS_PER_CALL**](QUESTIONS_PER_CALL.md) –
- [**QuestionView**](QuestionView.md) – A question with the candidates that still exist, and the input shown for it.
- [**logger**](logger.md) –
