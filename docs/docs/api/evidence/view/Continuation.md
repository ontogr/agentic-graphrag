---
title: agrag.evidence.view.Continuation
sidebar_label: Continuation
---

# `agrag.evidence.view.Continuation` \{#agrag-evidence-view-Continuation}

```python
Continuation(operation:str, arguments:tuple[Any, ...], item:int, offset:int, content:str) -> None
```

What a cursor of a view continues.

**Attributes:**

- [**operation**](#agrag-evidence-view-Continuation-operation) (<code>str</code>) – The operation that gave the cursor.
- [**arguments**](#agrag-evidence-view-Continuation-arguments) (<code>tuple\[Any, ...\]</code>) – The arguments that the operation runs again with.
- [**item**](#agrag-evidence-view-Continuation-item) (<code>int</code>) – The number of items that were delivered whole.
- [**offset**](#agrag-evidence-view-Continuation-offset) (<code>int</code>) – The number of characters of the next item that were delivered.
- [**content**](#agrag-evidence-view-Continuation-content) (<code>str</code>) – The digest of what the rest depends on, to see that it did not
  change.

## `arguments` \{#agrag-evidence-view-Continuation-arguments}

```python
arguments: tuple[Any, ...]
```

## `content` \{#agrag-evidence-view-Continuation-content}

```python
content: str
```

## `item` \{#agrag-evidence-view-Continuation-item}

```python
item: int
```

## `offset` \{#agrag-evidence-view-Continuation-offset}

```python
offset: int
```

## `operation` \{#agrag-evidence-view-Continuation-operation}

```python
operation: str
```
