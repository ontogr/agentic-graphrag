---
title: agrag.evidence.delivery.deliver
sidebar_label: deliver
---

# `agrag.evidence.delivery.deliver` \{#agrag-evidence-delivery-deliver}

```python
deliver(view:EvidenceView, start:Continuation, blocks:Sequence[Block], *, total:int, max_bytes:int | None, head:Callable[[int], str] = lambda _: '', cursor:str | None = None, state:str = '', interrupted:bool = False) -> RecordReply
```

Return the items that fit, or a piece of the first one when it does not fit.

**Parameters:**

- **view** (<code>[EvidenceView](../view/EvidenceView.md)</code>) – The view that keeps the continuation.
- **start** (<code>[Continuation](../view/Continuation.md)</code>) – Where the reply starts.
- **blocks** (<code>Sequence\[[Block](Block.md)\]</code>) – The items from there on. They can be fewer than `total` allows.
- **total** (<code>int</code>) – The number of items in the whole answer.
- **max_bytes** (<code>int | None</code>) – The most bytes of the text, as `sent_size` counts them.
- **head** (<code>Callable\\[[int\], str\]</code>) – Returns the first line of a reply whose last item has a given number.
- **cursor** (<code>str | None</code>) – The cursor that was given, or None for a new request.
- **state** (<code>str</code>) – The digest of the order of all items.
- **interrupted** (<code>bool</code>) – Whether a read failed that no item tells about.

**Returns:**

- <code>[RecordReply](../../common/data_models/record_view/RecordReply.md)</code> – The reply, with a cursor when items are left.

**Raises:**

- <code>[SearchCursorError](../cursors/SearchCursorError.md)</code> – The rest of the answer changed since the cursor was given.
- <code>ValueError</code> – `max_bytes` is too small to hold any text.
