---
title: agrag.ingestion.client_work.matches
sidebar_label: matches
---

# `agrag.ingestion.client_work.matches` \{#agrag-ingestion-client_work-matches}

Store, list and apply client match-verification work.

**Classes:**

- [**MatchResult**](MatchResult.md) – A client verdict on one stored pair.

**Functions:**

- [**apply_match_verdict**](apply_match_verdict.md) – Apply one client verdict, preserving any existing keep apart block.
- [**list_pending_matches**](list_pending_matches.md) – List pending pairs with their input and content version.
- [**pairs_from_resolution**](pairs_from_resolution.md) – Map a resolution batch's undecided pairs to stable entity ids.
- [**store_unverified_matches**](store_unverified_matches.md) – Write undecided pairs for clients, without resetting checked pairs.
- [**unverified_pair_id**](unverified_pair_id.md) – Return the order-independent id of a stored unverified pair.
