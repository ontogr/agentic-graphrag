---
title: agrag.evidence.cursors.SearchCursorError
sidebar_label: SearchCursorError
---

# `agrag.evidence.cursors.SearchCursorError` \{#agrag-evidence-cursors-SearchCursorError}

```python
SearchCursorError(reason:Literal['malformed', 'different_search', 'stale'], *, listing:bool = False) -> None
```

Bases: <code>ValueError</code>

A cursor that cannot continue the search or list it was passed to.

Start again without a cursor to get the current results.

**Attributes:**

- [**reason**](#agrag-evidence-cursors-SearchCursorError-reason) – `malformed` for text that is not a cursor, `different_search`
  for a cursor of another query, mode or scope, and `stale` when the
  ranked passages or their document versions are no longer the same.

## `reason` \{#agrag-evidence-cursors-SearchCursorError-reason}

```python
reason = reason
```
