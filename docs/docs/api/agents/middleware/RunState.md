---
title: agrag.agents.middleware.RunState
sidebar_label: RunState
---

# `agrag.agents.middleware.RunState` \{#agrag-agents-middleware-RunState}

```python
RunState(max_tool_calls:int, tool_calls:int = 0, budget_exhausted:bool = False, recording_failed:bool = False, recording_failures:list[str] = list(), retrieval_failed:bool = False, fetches:dict[str, Any] = dict(), consulted:dict[tuple[str, int | None], FetchOutcome] = dict(), shown_ids:set[str] = set(), read_document_keys:set[str] = set(), decisions_read:list[str] = list(), open_steps:dict[str, StepKind] = dict()) -> None
```

Mutable facts accumulated by tools and middleware during one run.

**Attributes:**

- [**max_tool_calls**](#agrag-agents-middleware-RunState-max_tool_calls) (<code>int</code>) – Tool calls allowed in the run.
- [**tool_calls**](#agrag-agents-middleware-RunState-tool_calls) (<code>int</code>) – Tool calls admitted so far.
- [**budget_exhausted**](#agrag-agents-middleware-RunState-budget_exhausted) (<code>bool</code>) – Whether the run reached its tool-call bound.
- [**recording_failed**](#agrag-agents-middleware-RunState-recording_failed) (<code>bool</code>) – Whether an event or decision write did not complete.
- [**recording_failures**](#agrag-agents-middleware-RunState-recording_failures) (<code>list\[str\]</code>) – Descriptions of the writes that did not complete.
- [**retrieval_failed**](#agrag-agents-middleware-RunState-retrieval_failed) (<code>bool</code>) – Whether a read failed, or a reply said a part was not read.
- [**fetches**](#agrag-agents-middleware-RunState-fetches) (<code>dict\[str, Any\]</code>) – Outcomes of the original text delivered whole, by evidence id.
- [**consulted**](#agrag-agents-middleware-RunState-consulted) (<code>dict\[tuple\[str, int | None\], [FetchOutcome](../../common/data_models/evidence/FetchOutcome.md)\]</code>) – Outcomes of all original text delivered, by evidence id and
  activation sequence.
- [**shown_ids**](#agrag-agents-middleware-RunState-shown_ids) (<code>set\[str\]</code>) – ev1 ids that a reply showed without the whole text being
  opened. An answer may cite them.
- [**read_document_keys**](#agrag-agents-middleware-RunState-read_document_keys) (<code>set\[str\]</code>) – Keys of documents whose text this run delivered.
  They are recorded on the task with every event.
- [**decisions_read**](#agrag-agents-middleware-RunState-decisions_read) (<code>list\[str\]</code>) – Ids of decisions whose content this run received.
- [**open_steps**](#agrag-agents-middleware-RunState-open_steps) (<code>dict\[str, [StepKind](../../common/data_models/task/StepKind.md)\]</code>) – Steps this run set in progress and has not yet resolved,
  by name, with their kind.

**Functions:**

- [**fail_recording**](#agrag-agents-middleware-RunState-fail_recording) – Mark that a write did not complete and keep its description.

## `budget_exhausted` \{#agrag-agents-middleware-RunState-budget_exhausted}

```python
budget_exhausted: bool = False
```

## `consulted` \{#agrag-agents-middleware-RunState-consulted}

```python
consulted: dict[tuple[str, int | None], FetchOutcome] = field(default_factory=dict)
```

## `decisions_read` \{#agrag-agents-middleware-RunState-decisions_read}

```python
decisions_read: list[str] = field(default_factory=list)
```

## `fail_recording` \{#agrag-agents-middleware-RunState-fail_recording}

```python
fail_recording(description:str) -> None
```

Mark that a write did not complete and keep its description.

## `fetches` \{#agrag-agents-middleware-RunState-fetches}

```python
fetches: dict[str, Any] = field(default_factory=dict)
```

## `max_tool_calls` \{#agrag-agents-middleware-RunState-max_tool_calls}

```python
max_tool_calls: int
```

## `open_steps` \{#agrag-agents-middleware-RunState-open_steps}

```python
open_steps: dict[str, StepKind] = field(default_factory=dict)
```

## `read_document_keys` \{#agrag-agents-middleware-RunState-read_document_keys}

```python
read_document_keys: set[str] = field(default_factory=set)
```

## `recording_failed` \{#agrag-agents-middleware-RunState-recording_failed}

```python
recording_failed: bool = False
```

## `recording_failures` \{#agrag-agents-middleware-RunState-recording_failures}

```python
recording_failures: list[str] = field(default_factory=list)
```

## `retrieval_failed` \{#agrag-agents-middleware-RunState-retrieval_failed}

```python
retrieval_failed: bool = False
```

## `shown_ids` \{#agrag-agents-middleware-RunState-shown_ids}

```python
shown_ids: set[str] = field(default_factory=set)
```

## `tool_calls` \{#agrag-agents-middleware-RunState-tool_calls}

```python
tool_calls: int = 0
```
