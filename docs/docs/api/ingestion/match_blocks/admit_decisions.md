---
title: agrag.ingestion.match_blocks.admit_decisions
sidebar_label: admit_decisions
---

# `agrag.ingestion.match_blocks.admit_decisions` \{#agrag-ingestion-match_blocks-admit_decisions}

```python
admit_decisions(decisions:list[MatchDecision], *, group_of:dict[UUID, set[UUID]], blocked_partners:dict[UUID, set[UUID]], names:dict[UUID, str]) -> tuple[list[MatchDecision], list[MatchDecision]]
```

Split decisions into admitted and refused, preserving input order.

A decision is refused when its two current groups already contain a
blocked pair, or when the names in the two groups cannot name one thing
together (see `numbers_compatible`). Groups are shared set objects: an
admitted decision merges its two groups in place so later decisions in the
same call see the updated membership.

**Parameters:**

- **decisions** (<code>list\[[MatchDecision](../resolved_entities/MatchDecision.md)\]</code>) – Match decisions to check, in the order they were decided.
- **group_of** (<code>dict\[UUID, set\[UUID\]\]</code>) – Current committed component for each entity.
- **blocked_partners** (<code>dict\[UUID, set\[UUID\]\]</code>) – Keep apart partners for each entity.
- **names** (<code>dict\[UUID, str\]</code>) – Stored name of each entity. A member without a name is not
  checked for numbers.

**Returns:**

- <code>tuple\[list\[[MatchDecision](../resolved_entities/MatchDecision.md)\], list\[[MatchDecision](../resolved_entities/MatchDecision.md)\]\]</code> – The admitted decisions and the refused decisions, each in input order.
