---
title: agrag.ingestion.resolved_entities
sidebar_label: resolved_entities
---

# `agrag.ingestion.resolved_entities` \{#agrag-ingestion-resolved_entities}

Non-destructive match persistence and resolved-entity computation.

**Classes:**

- [**Component**](Component.md) – One active-match component reached from a set of seeds.
- [**DeactivationResult**](DeactivationResult.md) – Resolved entities created after a match correction and stale ids removed.
- [**MatchDecision**](MatchDecision.md) – A confirmed non-exact entity match ready to persist.
- [**PruningResult**](PruningResult.md) – Ids removed by deletion-triggered pruning, and the groups left to rebuild.
- [**RebuildResult**](RebuildResult.md) – Derived entities created and match decisions that were refused.
- [**ResolvedEntityWriteError**](ResolvedEntityWriteError.md) – A job wrote its match edges but not the resolved entity built from them.

**Functions:**

- [**compute_resolved_entity**](compute_resolved_entity.md) – Compute a resolved entity from its current member data only.
- [**deactivate_match_and_rebuild**](deactivate_match_and_rebuild.md) – Deactivate a match and rebuild the components it separated.
- [**decisions_by_component**](decisions_by_component.md) – Map resolution evidence to raw ids and group it by connected component.
- [**fetch_active_component_members**](fetch_active_component_members.md) – Return each active-match component reached from the seeds, once.
- [**list_match_blocks**](list_match_blocks.md) – Return committed keep apart blocks in creation-time order.
- [**list_matches**](list_matches.md) – Return committed match records in decided-time order.
- [**match_decision_components**](match_decision_components.md) – Group persisted match decisions by their connected raw component.
- [**match_id_for**](match_id_for.md) – Return the order-independent deterministic id for an entity match.
- [**prune_orphaned_entities**](prune_orphaned_entities.md) – Delete candidates with no open-chunk evidence and report their groups.
- [**rebuild_resolved_entities**](rebuild_resolved_entities.md) – Rebuild the resolved entity of each committed component from its seeds.
- [**write_matches_and_rebuild**](write_matches_and_rebuild.md) – Persist admitted matches and rebuild each component they change.

**Attributes:**

- [**MatchComponent**](MatchComponent.md) – One connected component: its match decisions and its raw member entities.
- [**PAGE_SIZE_DEFAULT**](PAGE_SIZE_DEFAULT.md) –
- [**PAGE_SIZE_MAX**](PAGE_SIZE_MAX.md) –
