---
title: agrag.evidence.view
sidebar_label: view
---

# `agrag.evidence.view` \{#agrag-evidence-view}

Keep one caller's view of the graph, and the short ids of what it has shown.

A view is bound to a graph, a document scope and the state of the documents in that
scope. It gives each record that it shows a handle such as `E1`, and a handle names
the same record for as long as the view is open. Every read checks the scope and the
state again. Only what the caller may see decides the state, so a change elsewhere
in the graph does not show.

**Classes:**

- [**Continuation**](Continuation.md) – What a cursor of a view continues.
- [**EvidenceView**](EvidenceView.md) – One caller's view. `open_view` makes it, and only the host may hold it.
- [**ViewChangedError**](ViewChangedError.md) – The view cannot be used for this call. Open a new one.
- [**ViewDocument**](ViewDocument.md) – The current version of one document in the view.

**Functions:**

- [**check_view**](check_view.md) – Check that a view is the one a caller means and still shows the present state.
- [**is_handle**](is_handle.md) – Return whether a text has the form of a handle.
- [**open_view**](open_view.md) – Open a view of the graph for one caller.
