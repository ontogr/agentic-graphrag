---
title: agrag.common.data_models.record_view
sidebar_label: record_view
---

# `agrag.common.data_models.record_view` \{#agrag-common-data_models-record_view}

Models for reading records by the short ids that one view of the graph gives out.

A handle such as `E1` stands for one stored record as long as a view is open. The
view keeps the stored ids, so no text for a model has to hold them.

**Classes:**

- [**HandleKind**](HandleKind.md) – The kinds of record that a handle can stand for, by its first letter.
- [**ItemStatus**](ItemStatus.md) – What happened to one requested handle.
- [**RecordAddress**](RecordAddress.md) – The stored record behind a handle.
- [**RecordGroup**](RecordGroup.md) – The rows of one kind of record that a search found.
- [**RecordReply**](RecordReply.md) – Records as text for a model, or a part of them that can be continued.
- [**ReplyItem**](ReplyItem.md) – One item that a reply delivers, whole or in part.
- [**SourceScope**](SourceScope.md) – How much original text to return for a span or a passage.
