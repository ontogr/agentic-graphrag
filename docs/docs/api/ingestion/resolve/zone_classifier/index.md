---
title: agrag.ingestion.resolve.zone_classifier
sidebar_label: zone_classifier
---

# `agrag.ingestion.resolve.zone_classifier` \{#agrag-ingestion-resolve-zone_classifier}

The name gate and pair selection for entity-resolution LLM review.

**Functions:**

- [**name_pair_gate**](name_pair_gate.md) – Return the reason non-exact names cannot merge, or None if allowed.
- [**select_llm_pairs**](select_llm_pairs.md) – Rank ambiguous candidates for LLM review and keep the first `max_pairs`.

**Attributes:**

- [**DEFAULT_LLM_CONCURRENCY**](DEFAULT_LLM_CONCURRENCY.md) –
- [**DIGIT_TOKEN_PATTERN**](DIGIT_TOKEN_PATTERN.md) –
- [**DISCARD_THRESHOLD**](DISCARD_THRESHOLD.md) –
- [**LONG_NAME_CHARS**](LONG_NAME_CHARS.md) –
- [**MAX_LLM_PAIRS**](MAX_LLM_PAIRS.md) –
