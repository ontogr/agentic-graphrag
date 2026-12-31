---
title: agrag.evidence.delivery.Block
sidebar_label: Block
---

# `agrag.evidence.delivery.Block` \{#agrag-evidence-delivery-Block}

```python
Block(handle:str, status:ItemStatus, text:str, documents:tuple[str, ...] = (), evidence_id:str | None = None) -> None
```

The text of one item, which is split only when it is larger than a reply.

**Attributes:**

- [**handle**](#agrag-evidence-delivery-Block-handle) (<code>str</code>) – The handle of the item.
- [**status**](#agrag-evidence-delivery-Block-status) (<code>[ItemStatus](../../common/data_models/record_view/ItemStatus.md)</code>) – What happened to the item.
- [**text**](#agrag-evidence-delivery-Block-text) (<code>str</code>) – The text of the item.
- [**documents**](#agrag-evidence-delivery-Block-documents) (<code>tuple\[str, ...\]</code>) – Keys of the documents that the text shows without a document handle.
- [**evidence_id**](#agrag-evidence-delivery-Block-evidence_id) (<code>str | None</code>) – The evidence id that the text prints for its original text.

## `documents` \{#agrag-evidence-delivery-Block-documents}

```python
documents: tuple[str, ...] = ()
```

## `evidence_id` \{#agrag-evidence-delivery-Block-evidence_id}

```python
evidence_id: str | None = None
```

## `handle` \{#agrag-evidence-delivery-Block-handle}

```python
handle: str
```

## `status` \{#agrag-evidence-delivery-Block-status}

```python
status: ItemStatus
```

## `text` \{#agrag-evidence-delivery-Block-text}

```python
text: str
```
