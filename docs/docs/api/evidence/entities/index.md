---
title: agrag.evidence.entities
sidebar_label: entities
---

# `agrag.evidence.entities` \{#agrag-evidence-entities}

Read the matched groups of entities and the passages that mention them.

An entity or group is returned only with the passages that mention it, and only
when at least one of those passages is in the caller's scope. Each passage is an
evidence id. An entity whose passages are all superseded is returned as
unsupported, with no passages.

**Classes:**

- [**VisibleGroup**](VisibleGroup.md) – A matched group, with the members that have a passage in scope.

**Functions:**

- [**read_mentions**](read_mentions.md) – Return every current passage in scope that mentions one of the entities.
- [**supporting_passage**](supporting_passage.md) – Build the public support entry for a visible chunk.
- [**visible_groups**](visible_groups.md) – Return the matched group of each id, with the members that are in scope.
