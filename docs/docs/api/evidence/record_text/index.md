---
title: agrag.evidence.record_text
sidebar_label: record_text
---

# `agrag.evidence.record_text` \{#agrag-evidence-record_text}

Write stored records and original text as short rows or in full, for a model.

A row holds stored words only and is never cut inside a sentence. What a row leaves
out is named at its end. Extracted records and original text have different labels.

**Functions:**

- [**claim_text**](claim_text.md) – Return a claim with the original words that it cites.
- [**counted**](counted.md) – Return a number with its noun in the form that fits it.
- [**document_name**](document_name.md) – Return the title and the handle of a document.
- [**document_text**](document_text.md) – Return what is stored about the current version of a document.
- [**entity_text**](entity_text.md) – Return everything stored about an entity, with the number of its links.
- [**place**](place.md) – Return the document and headings of a passage, and where its text stands.
- [**record_rows**](record_rows.md) – Return one row for each record, and give each of them a handle.
- [**relation_text**](relation_text.md) – Return everything stored about a relation, with every quote.
- [**row_documents**](row_documents.md) – Return the documents that the row of a record shows without a document handle.

**Attributes:**

- [**Record**](Record.md) –
