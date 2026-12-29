---
title: agrag.evidence.paths
sidebar_label: paths
---

# `agrag.evidence.paths` \{#agrag-evidence-paths}

Find the shortest chains of stated relations between two entities.

Only a relation that a visible passage states joins two entities here, in either
direction. A shared passage, a shared claim or a possible match joins nothing. A
matched group is one entity, as everywhere in a view.

The search goes out from the start one step at a time. It keeps what it has read, so
a search that runs out of time goes on from there. The chains are counted and picked
by number, and never all built, because their number can grow much faster than the
graph.

**Functions:**

- [**find_paths**](find_paths.md) – Return the shortest chains of stated relations between two entities.
