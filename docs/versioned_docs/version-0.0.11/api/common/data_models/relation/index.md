---
title: agrag.common.data_models.relation
sidebar_label: relation
---

# `agrag.common.data_models.relation` \{#agrag-common-data_models-relation}

The canonical, deduped graph relationship that merge mechanics produces.

**Classes:**

- [**Relation**](Relation-ref.md) – A resolved relationship between two Entity nodes.

**Functions:**

- [**current_text_ids**](current_text_ids.md) – Return the ids of the stored texts that are not marked out of date.
- [**listed_text_ids**](listed_text_ids.md) – Return the ids of every stored text, including the ones marked out of date.
- [**quotes_by_chunk**](quotes_by_chunk.md) – Return the stored quote of each chunk, by chunk id.
- [**relation_text_id**](relation_text_id.md) – Return the id of one text of a relation.
- [**stored_quote**](stored_quote.md) – Return one quote as a relation stores it, after the id of its chunk.
- [**stored_text**](stored_text.md) – Return one text of a relation as the relation stores it.
- [**vectors_of_stored_texts**](vectors_of_stored_texts.md) – Return the vector of each stored text that carries one.

**Attributes:**

- [**OUT_OF_DATE_MARK**](OUT_OF_DATE_MARK.md) –
- [**QUOTES_PROPERTY**](QUOTES_PROPERTY.md) –
- [**TEXTS_PROPERTY**](TEXTS_PROPERTY.md) –
