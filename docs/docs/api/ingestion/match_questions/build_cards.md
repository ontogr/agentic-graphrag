---
title: agrag.ingestion.match_questions.build_cards
sidebar_label: build_cards
---

# `agrag.ingestion.match_questions.build_cards` \{#agrag-ingestion-match_questions-build_cards}

```python
build_cards(graph_store:GraphStore | GraphStoreTransaction, anchors:Sequence[UUID], *, numbers:Mapping[UUID, int] | None = None) -> dict[UUID, dict[str, object]]
```

Build the card that shows the group of each anchor.

**Parameters:**

- **graph_store** (<code>[GraphStore](../../graphdb/base/GraphStore.md) | [GraphStoreTransaction](../../graphdb/base/GraphStoreTransaction.md)</code>) – Where the entities live.
- **anchors** (<code>Sequence\[UUID\]</code>) – The entities to show. Each card covers the whole group of its
  anchor.
- **numbers** (<code>Mapping\[UUID, int\] | None</code>) – The card number of every entity behind the cards. With numbers,
  an end on a card is named with its number, and a relation that joins
  two cards is shown only on the card with the lower number. Without
  numbers, no relation joins two cards.

**Returns:**

- <code>dict\[UUID, dict\[str, object\]\]</code> – The card of each anchor that exists, keyed by the anchor's id.
