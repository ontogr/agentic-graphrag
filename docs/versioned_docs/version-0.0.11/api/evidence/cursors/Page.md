---
title: agrag.evidence.cursors.Page
sidebar_label: Page
---

# `agrag.evidence.cursors.Page` \{#agrag-evidence-cursors-Page}

```python
Page(records:list[_RecordT], offset:int, total:int, next_cursor:str | None) -> None
```

Bases: <code>Generic\[\_RecordT\]</code>

Part of a list.

**Attributes:**

- [**records**](#agrag-evidence-cursors-Page-records) (<code>list\[\_RecordT\]</code>) – The records of the page.
- [**offset**](#agrag-evidence-cursors-Page-offset) (<code>int</code>) – The number of records before the page.
- [**total**](#agrag-evidence-cursors-Page-total) (<code>int</code>) – The number of records in the whole list.
- [**next_cursor**](#agrag-evidence-cursors-Page-next_cursor) (<code>str | None</code>) – Continues the list after the page, or None at its end.

## `next_cursor` \{#agrag-evidence-cursors-Page-next_cursor}

```python
next_cursor: str | None
```

## `offset` \{#agrag-evidence-cursors-Page-offset}

```python
offset: int
```

## `records` \{#agrag-evidence-cursors-Page-records}

```python
records: list[_RecordT]
```

## `total` \{#agrag-evidence-cursors-Page-total}

```python
total: int
```
