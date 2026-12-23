---
title: agrag.common.text.sentence_spans
sidebar_label: sentence_spans
---

# `agrag.common.text.sentence_spans` \{#agrag-common-text-sentence_spans}

```python
sentence_spans(text:str) -> list[tuple[int, int]]
```

Return the character offsets of each sentence in text, in order.

A blank line always ends a sentence. Inside a block, a sentence ends at
`.`, `!` or `?` (with optional closing quotes or brackets) followed
by whitespace and a capital letter, digit or opening quote. A period after
a known abbreviation such as `Mr` or a single capital initial does not
end a sentence.

Spans never include surrounding whitespace. Each span is half-open, so
`text[start:end]` gives the sentence.

**Parameters:**

- **text** (<code>str</code>) – The text to split.

**Returns:**

- <code>list\[tuple\[int, int\]\]</code> – A list of `(start, end)` offsets. Empty or all-whitespace text gives
- <code>list\[tuple\[int, int\]\]</code> – an empty list.
