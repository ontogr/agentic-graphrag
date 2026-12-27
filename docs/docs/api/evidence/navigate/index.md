---
title: agrag.evidence.navigate
sidebar_label: navigate
---

# `agrag.evidence.navigate` \{#agrag-evidence-navigate}

Navigate from one evidence passage to the passage before or after it.

A navigation call starts from an evidence id and returns the passage before or after
it in reading order, within one document version. Every returned passage belongs to
a document in the caller's scope, and it is read in the version the starting id
names, so a superseded id keeps its own neighbors.

**Functions:**

- [**navigate_document_tree**](navigate_document_tree.md) – Return the passages before or after one evidence id in reading order.
- [**version_status_of**](version_status_of.md) – Return whether the version of the starting chunk is the current one.
