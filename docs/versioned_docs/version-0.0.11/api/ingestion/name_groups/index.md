---
title: agrag.ingestion.name_groups
sidebar_label: name_groups
---

# `agrag.ingestion.name_groups` \{#agrag-ingestion-name_groups}

Ask which mentions are the same thing, and join those that are.

A raw entity is one name in one passage. Two steps join them, and a client
answers both with the same kind of question: numbered cards that it sorts into
groups.

1. Equal names. Once a document is complete, every name with mentions that nobody
   has placed yet is a question. Different groups are kept apart.
1. Similar names. The search for similar names leaves open pairs of entities. A
   question shows the entities of the asking name and whole names from its open
   pairs. Its answer adds matches only.

Questions are read from the graph each time and never stored. A mention is placed
when an answered pair joins it to another mention of its name. Pairs go away with
their mentions, so a name is asked again when the mention that held a group
together is deleted.

**Classes:**

- [**GroupQuestion**](GroupQuestion.md) – Numbered units to sort into things.
- [**OpenPair**](OpenPair.md) – A pair of similar entities that nobody has compared yet.
- [**Unit**](Unit.md) – What one number of a question stands for.

**Functions:**

- [**apply_group_answer**](apply_group_answer.md) – Apply one answer to a question about equal or similar names.
- [**close_settled_pairs**](close_settled_pairs.md) – Close the open pairs whose ends are one thing, or kept apart, by now.
- [**find_open_question**](find_open_question.md) – Return the open question with an id, or None once it is answered.
- [**list_group_items**](list_group_items.md) – List questions for a client: equal names first, then similar names.
- [**open_name_questions**](open_name_questions.md) – Return the names with a mention that nobody has placed yet.
- [**open_similar_questions**](open_similar_questions.md) – Return the questions about similar names, and the pairs that need none.
- [**waiting_documents**](waiting_documents.md) – Return the keys of documents that still publish or wait for extraction.
- [**write_group_answer**](write_group_answer.md) – Join the groups of an answer, completely or not at all.

**Attributes:**

- [**GROUP_ITEM_PREFIXES**](GROUP_ITEM_PREFIXES.md) –
- [**MAX_KNOWN_CARDS**](MAX_KNOWN_CARDS.md) –
- [**MAX_NAME_CARDS**](MAX_NAME_CARDS.md) –
- [**NAME_ITEM_PREFIX**](NAME_ITEM_PREFIX.md) –
- [**SIMILAR_CARDS**](SIMILAR_CARDS.md) –
- [**SIMILAR_ITEM_PREFIX**](SIMILAR_ITEM_PREFIX.md) –
