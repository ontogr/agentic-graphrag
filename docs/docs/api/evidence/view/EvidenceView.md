---
title: agrag.evidence.view.EvidenceView
sidebar_label: EvidenceView
---

# `agrag.evidence.view.EvidenceView` \{#agrag-evidence-view-EvidenceView}

```python
EvidenceView(view_id:str, store:GraphStore, scope:frozenset[str], timeout:float | None, revision:str, schema:GraphSchema, resolved:ResolvedScope, documents:Mapping[str, ViewDocument], tag:str = '', _given:dict[HandleKind, int] = (lambda: defaultdict(int))(), _addresses:dict[str, RecordAddress] = dict(), _handles:dict[tuple[HandleKind, str], str] = dict(), _continuations:dict[str, Continuation] = dict(), _earlier:Mapping[HandleKind, int] = dict(), _shown_as:dict[str, str] = dict()) -> None
```

One caller's view. `open_view` makes it, and only the host may hold it.

**Attributes:**

- [**view_id**](#agrag-evidence-view-EvidenceView-view_id) (<code>str</code>) – The id that ties a handle to this view.
- [**store**](#agrag-evidence-view-EvidenceView-store) (<code>[GraphStore](../../graphdb/base/GraphStore.md)</code>) – The graph store to read.
- [**scope**](#agrag-evidence-view-EvidenceView-scope) (<code>frozenset\[str\]</code>) – Keys of the documents that the caller may read.
- [**timeout**](#agrag-evidence-view-EvidenceView-timeout) (<code>float | None</code>) – Timeout in seconds for each store read.
- [**revision**](#agrag-evidence-view-EvidenceView-revision) (<code>str</code>) – The digest of what the caller could see when the view was opened.
- [**schema**](#agrag-evidence-view-EvidenceView-schema) (<code>[GraphSchema](../../common/data_models/graph_schema/GraphSchema.md)</code>) – The stored schema.
- [**resolved**](#agrag-evidence-view-EvidenceView-resolved) (<code>ResolvedScope</code>) – The documents that the scope matched, and the entries that matched
  none.
- [**documents**](#agrag-evidence-view-EvidenceView-documents) (<code>Mapping\[str, [ViewDocument](ViewDocument.md)\]</code>) – The documents in scope, by key.
- [**tag**](#agrag-evidence-view-EvidenceView-tag) (<code>str</code>) – The letters at the end of every handle of this caller.

**Functions:**

- [**address**](#agrag-evidence-view-EvidenceView-address) – Return the stored record behind a handle, or None when it has none here.
- [**handle**](#agrag-evidence-view-EvidenceView-handle) – Return the handle of a visible record, and give it one the first time.
- [**is_earlier**](#agrag-evidence-view-EvidenceView-is_earlier) – Return whether a handle was given out by another view of a caller.
- [**keep**](#agrag-evidence-view-EvidenceView-keep) – Return the cursor of a continuation. It is valid while the view is open.
- [**require**](#agrag-evidence-view-EvidenceView-require) – Raise `ViewChangedError` for another view id or another scope.
- [**resume**](#agrag-evidence-view-EvidenceView-resume) – Return what a cursor continues.
- [**show_as**](#agrag-evidence-view-EvidenceView-show_as) – Give some entity ids the handle of the id that shows their group.

## `address` \{#agrag-evidence-view-EvidenceView-address}

```python
address(handle:str) -> RecordAddress | None
```

Return the stored record behind a handle, or None when it has none here.

## `documents` \{#agrag-evidence-view-EvidenceView-documents}

```python
documents: Mapping[str, ViewDocument]
```

## `handle` \{#agrag-evidence-view-EvidenceView-handle}

```python
handle(kind:HandleKind, record_id:str, passage_id:str | None = None) -> str
```

Return the handle of a visible record, and give it one the first time.

**Parameters:**

- **kind** (<code>[HandleKind](../../common/data_models/record_view/HandleKind.md)</code>) – The kind of the record.
- **record_id** (<code>str</code>) – Its stored id, as in `RecordAddress`.
- **passage_id** (<code>str | None</code>) – For a span, the passage that holds it.

**Returns:**

- <code>str</code> – The handle. Handles are numbered by kind in the order they are given.

## `is_earlier` \{#agrag-evidence-view-EvidenceView-is_earlier}

```python
is_earlier(handle:str) -> bool
```

Return whether a handle was given out by another view of a caller.

That is a view that this one follows, or one with another tag.

## `keep` \{#agrag-evidence-view-EvidenceView-keep}

```python
keep(continuation:Continuation) -> str
```

Return the cursor of a continuation. It is valid while the view is open.

No cursor is dropped before that, so memory grows with the number of different
places that replies stopped at. Each one holds its request and never an
answer, and the same place gives the same cursor. All of it goes with the
view.

## `require` \{#agrag-evidence-view-EvidenceView-require}

```python
require(view_id:str, scope:frozenset[str]) -> None
```

Raise `ViewChangedError` for another view id or another scope.

## `resolved` \{#agrag-evidence-view-EvidenceView-resolved}

```python
resolved: ResolvedScope
```

## `resume` \{#agrag-evidence-view-EvidenceView-resume}

```python
resume(operation:str, cursor:str) -> Continuation
```

Return what a cursor continues.

**Raises:**

- <code>[SearchCursorError](../cursors/SearchCursorError.md)</code> – The cursor is not of this view or of this operation.

## `revision` \{#agrag-evidence-view-EvidenceView-revision}

```python
revision: str
```

## `schema` \{#agrag-evidence-view-EvidenceView-schema}

```python
schema: GraphSchema
```

## `scope` \{#agrag-evidence-view-EvidenceView-scope}

```python
scope: frozenset[str]
```

## `show_as` \{#agrag-evidence-view-EvidenceView-show_as}

```python
show_as(shown:Mapping[str, str]) -> None
```

Give some entity ids the handle of the id that shows their group.

A read in a part of the scope can show a matched group by another member
than this view does. Both are the same entity here.

## `store` \{#agrag-evidence-view-EvidenceView-store}

```python
store: GraphStore
```

## `tag` \{#agrag-evidence-view-EvidenceView-tag}

```python
tag: str = ''
```

## `timeout` \{#agrag-evidence-view-EvidenceView-timeout}

```python
timeout: float | None
```

## `view_id` \{#agrag-evidence-view-EvidenceView-view_id}

```python
view_id: str
```
