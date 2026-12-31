---
title: agrag.evidence.delivery.sent_size
sidebar_label: sent_size
---

# `agrag.evidence.delivery.sent_size` \{#agrag-evidence-delivery-sent_size}

```python
sent_size(text:str) -> int
```

Return the UTF-8 bytes of a text as JSON sends it, without the outer quotes.

A tool result travels as JSON, where quotes and line ends take two bytes.
