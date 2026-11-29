---
title: agrag.evidence.themes
sidebar_label: themes
---

# `agrag.evidence.themes` \{#agrag-evidence-themes}

Find themes: entity communities with the passages that mention their members.

A theme comes from the last community detection run, so its membership can be
stale. Membership that has since become invisible is filtered by the query, so
no hidden or out-of-scope passage can appear; documents added after the last
run are absent until the next run. Only passages and typed members are returned,
never community report text, because a community node carries no document
scope. A report is hidden when one of its members has no effective type, or
when a relation or endpoint pair used to build it is no longer allowed by the
stored schema.

**Functions:**

- [**search_themes**](search_themes.md) – Find up to `limit` themes whose member passages match a query.
