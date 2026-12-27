---
title: agrag.evidence.reader
sidebar_label: reader
---

# `agrag.evidence.reader` \{#agrag-evidence-reader}

Read the five retrieval operations from one view of the graph.

An `EvidenceReader` holds the view that gives its short ids. Each call answers from
that view, and the reader replaces the view when the graph changed. The reader keeps
no other state, so a caller decides what to remember from the replies.

**Classes:**

- [**EvidenceReader**](EvidenceReader.md) – Answer retrieval calls from one view of the graph.
- [**GraphReadError**](GraphReadError.md) – A call that failed because the graph could not be read.
- [**PageReply**](PageReply.md) – A reply that lists records, with the view that its ids belong to.
- [**ReadError**](ReadError.md) – A call that the reader cannot answer. The message says what to do.
- [**SearchReply**](SearchReply.md) – The groups of a search, with the view that their ids belong to.
