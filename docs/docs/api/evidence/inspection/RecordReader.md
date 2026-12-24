---
title: agrag.evidence.inspection.RecordReader
sidebar_label: RecordReader
---

# `agrag.evidence.inspection.RecordReader` \{#agrag-evidence-inspection-RecordReader}

```python
RecordReader(result:type[_ResultT], find:Callable[[View, str], Awaitable[tuple[Any, Any] | None]], readers:Mapping[Any, Reader]) -> None
```

Bases: <code>Generic\[\_ResultT\]</code>

How one kind of record is read.

**Attributes:**

- [**result**](#agrag-evidence-inspection-RecordReader-result) (<code>type\[\_ResultT\]</code>) – The model of the outcome.
- [**find**](#agrag-evidence-inspection-RecordReader-find) (<code>Callable\[\[[View](View.md), str\], Awaitable\[tuple\[Any, Any\] | None\]\]</code>) – Returns the public record and what the readers need, or None when
  the record is not visible.
- [**readers**](#agrag-evidence-inspection-RecordReader-readers) (<code>Mapping\[Any, [Reader](Reader.md)\]</code>) – The reader of each category.

## `find` \{#agrag-evidence-inspection-RecordReader-find}

```python
find: Callable[[View, str], Awaitable[tuple[Any, Any] | None]]
```

## `readers` \{#agrag-evidence-inspection-RecordReader-readers}

```python
readers: Mapping[Any, Reader]
```

## `result` \{#agrag-evidence-inspection-RecordReader-result}

```python
result: type[_ResultT]
```
