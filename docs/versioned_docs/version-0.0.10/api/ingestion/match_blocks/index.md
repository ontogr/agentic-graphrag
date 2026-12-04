---
title: agrag.ingestion.match_blocks
sidebar_label: match_blocks
---

# `agrag.ingestion.match_blocks` \{#agrag-ingestion-match_blocks}

Keep apart blocks, admission checks, and their graph writes.

**Functions:**

- [**acquire_match_write_lock**](acquire_match_write_lock.md) – Acquire the graph's shared lock before reading or changing matches.
- [**admit_decisions**](admit_decisions.md) – Split decisions into admitted and refused, preserving input order.
- [**fetch_blocked_partners**](fetch_blocked_partners.md) – Return keep apart partners among the given entities.
- [**keep_apart_id**](keep_apart_id.md) – Return the order-independent id of a pair's keep apart block.
- [**lift_keep_apart**](lift_keep_apart.md) – Delete the block on a pair so a later call may match it again.
- [**write_keep_apart_blocks**](write_keep_apart_blocks.md) – Upsert keep apart blocks for each pair in an open transaction.
- [**write_model_blocks**](write_model_blocks.md) – Write standalone model rejections under the match-write lock.
