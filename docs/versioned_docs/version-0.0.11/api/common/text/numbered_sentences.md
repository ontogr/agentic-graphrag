---
title: agrag.common.text.numbered_sentences
sidebar_label: numbered_sentences
---

# `agrag.common.text.numbered_sentences` \{#agrag-common-text-numbered_sentences}

```python
numbered_sentences(text:str) -> str
```

Return the sentences of text as numbered lines such as `[1] First.`.

Each line holds one sentence from `sentence_spans` with every run of
whitespace collapsed to one space. Numbers are 1-based. A sentence number
`n` maps back to `sentence_spans(text)[n - 1]`.

**Parameters:**

- **text** (<code>str</code>) – The text to split and number.

**Returns:**

- <code>str</code> – The numbered sentences joined with newlines. Empty or all-whitespace
- <code>str</code> – text gives an empty string.
