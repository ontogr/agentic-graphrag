---
title: agrag.evidence.records
sidebar_label: records
---

# `agrag.evidence.records` \{#agrag-evidence-records}

Open records and list their links by handle, and deliver the answer in parts.

Every call reads the graph again under the scope of the caller, and checks the view
after its reads. A cursor keeps the request and not the answer.

**Functions:**

- [**open_records**](open_records.md) – Return the full stored record or the original text behind each handle.
- [**passages_of**](passages_of.md) – Return the current passages of a document, in reading order.
- [**refusal**](refusal.md) – Return why a handle stands for nothing here, without a sign of hidden records.

**Attributes:**

- [**FAILED_TEXT**](FAILED_TEXT.md) –
- [**NOT_OPEN_TEXT**](NOT_OPEN_TEXT.md) –
