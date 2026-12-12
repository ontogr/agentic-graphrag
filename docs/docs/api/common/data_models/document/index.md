---
title: agrag.common.data_models.document
sidebar_label: document
---

# `agrag.common.data_models.document` \{#agrag-common-data_models-document}

The Document model: one unit of source text, before chunking.

**Classes:**

- [**Document**](Document-ref.md) – One unit of source text, before chunking.
- [**DocumentFamily**](DocumentFamily.md) – The shape of a document's source.
- [**DocumentSection**](DocumentSection.md) – One heading of a document and the content directly under it.
- [**DocumentSummary**](DocumentSummary.md) – Identity and current version of one stored document.
- [**SourceFormat**](SourceFormat.md) – A source format that a loader can read.
- [**Unit**](Unit.md) – One piece of content in a section, such as a paragraph or a table.
- [**UnitKind**](UnitKind.md) – The kind of content in a unit.

**Functions:**

- [**extraction_title**](extraction_title.md) – Return a single prompt line without delimiters or the inline placeholder.

**Attributes:**

- [**DOCUMENT_LABEL**](DOCUMENT_LABEL.md) –
