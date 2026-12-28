---
title: agrag.evidence.reader.SearchReply
sidebar_label: SearchReply
---

# `agrag.evidence.reader.SearchReply` \{#agrag-evidence-reader-SearchReply}

```python
SearchReply(view:EvidenceView, text:str, groups:list[RecordGroup], nothing_known:bool) -> None
```

The groups of a search, with the view that their ids belong to.

**Attributes:**

- [**view**](#agrag-evidence-reader-SearchReply-view) (<code>[EvidenceView](../view/EvidenceView.md)</code>) – The view that the groups belong to.
- [**text**](#agrag-evidence-reader-SearchReply-text) (<code>str</code>) – The reply as shown to a caller. When nothing is known, it is the
  reason, and the caller should raise it as an error.
- [**groups**](#agrag-evidence-reader-SearchReply-groups) (<code>list\[[RecordGroup](../../common/data_models/record_view/RecordGroup.md)\]</code>) – The groups in their order.
- [**nothing_known**](#agrag-evidence-reader-SearchReply-nothing_known) (<code>bool</code>) – Whether no kind of record could be searched.

## `groups` \{#agrag-evidence-reader-SearchReply-groups}

```python
groups: list[RecordGroup]
```

## `nothing_known` \{#agrag-evidence-reader-SearchReply-nothing_known}

```python
nothing_known: bool
```

## `text` \{#agrag-evidence-reader-SearchReply-text}

```python
text: str
```

## `view` \{#agrag-evidence-reader-SearchReply-view}

```python
view: EvidenceView
```
