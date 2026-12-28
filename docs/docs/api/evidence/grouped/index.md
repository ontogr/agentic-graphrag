---
title: agrag.evidence.grouped
sidebar_label: grouped
---

# `agrag.evidence.grouped` \{#agrag-evidence-grouped}

Search the four kinds of record at once and return one list of rows for each kind.

Every group is found by its own route, and no group is ranked against another. The
graph routes give several ranked lists. Their hits are joined by taking the first of
each list, then the second of each, in the order in which `discover` returns the
lists. A record that several lists found keeps its first place. No score is compared
and nothing is ranked anew. The passages keep the order of the passage search.

**Functions:**

- [**search_records**](search_records.md) – Return rows of entities, relationships, claims and passages for one question.

**Attributes:**

- [**DEFAULT_GROUP_ROWS**](DEFAULT_GROUP_ROWS.md) –
