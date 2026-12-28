---
title: agrag.evidence.delivery
sidebar_label: delivery
---

# `agrag.evidence.delivery` \{#agrag-evidence-delivery}

Deliver an answer as text in parts that a caller can continue.

Whole items are delivered while they fit, and only an item that is larger than a
reply is split. A piece says which characters it holds, so nothing is cut without a
sign.

**Classes:**

- [**Block**](Block.md) – The text of one item, which is split only when it is larger than a reply.

**Functions:**

- [**deliver**](deliver.md) – Return the items that fit, or a piece of the first one when it does not fit.
- [**sent_size**](sent_size.md) – Return the UTF-8 bytes of a text as JSON sends it, without the outer quotes.
