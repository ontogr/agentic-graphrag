---
title: agrag.agents.result.AgentRunResult
sidebar_label: AgentRunResult
---

# `agrag.agents.result.AgentRunResult` \{#agrag-agents-result-AgentRunResult}

Bases: <code>TypedDict</code>

Outcome, answer, evidence references and conversation for one run.

**Attributes:**

- [**answer**](#agrag-agents-result-AgentRunResult-answer) (<code>str</code>) – Final Markdown answer with validated inline evidence IDs replaced
  by numbered references and a Sources list. HTTP(S) sources become
  links. Invalid citations stay visible.
- [**status**](#agrag-agents-result-AgentRunResult-status) (<code>Literal['answered', 'insufficient_evidence', 'partial_retrieval', 'partial', 'recording_failed', 'budget_exhausted']</code>) – Outcome after evidence, write and budget checks.
- [**citations**](#agrag-agents-result-AgentRunResult-citations) (<code>list\[[FetchOutcome](../../common/data_models/evidence/FetchOutcome.md)\]</code>) – Complete fetched evidence supporting the answer, with canonical
  IDs and stored source metadata. A narrower cited span retains its
  actual fetched parent here.
- [**invalid_citations**](#agrag-agents-result-AgentRunResult-invalid_citations) (<code>list\[str\]</code>) – Cited evidence ids that did not pass validation.
- [**recording_failures**](#agrag-agents-result-AgentRunResult-recording_failures) (<code>list\[str\]</code>) – Descriptions of task writes that did not complete.
- [**decisions_read**](#agrag-agents-result-AgentRunResult-decisions_read) (<code>list\[str\]</code>) – Ids of decisions whose content the run received.
- [**task**](#agrag-agents-result-AgentRunResult-task) (<code>[AgentTaskRef](AgentTaskRef.md) | None</code>) – Task name and latest persisted event sequence, or None when the run
  had no task name.
- [**messages**](#agrag-agents-result-AgentRunResult-messages) (<code>list\[Any\]</code>) – Messages produced by the agent.

## `answer` \{#agrag-agents-result-AgentRunResult-answer}

```python
answer: str
```

## `citations` \{#agrag-agents-result-AgentRunResult-citations}

```python
citations: list[FetchOutcome]
```

## `decisions_read` \{#agrag-agents-result-AgentRunResult-decisions_read}

```python
decisions_read: list[str]
```

## `invalid_citations` \{#agrag-agents-result-AgentRunResult-invalid_citations}

```python
invalid_citations: list[str]
```

## `messages` \{#agrag-agents-result-AgentRunResult-messages}

```python
messages: list[Any]
```

## `recording_failures` \{#agrag-agents-result-AgentRunResult-recording_failures}

```python
recording_failures: list[str]
```

## `status` \{#agrag-agents-result-AgentRunResult-status}

```python
status: Literal['answered', 'insufficient_evidence', 'partial_retrieval', 'partial', 'recording_failed', 'budget_exhausted']
```

## `task` \{#agrag-agents-result-AgentRunResult-task}

```python
task: AgentTaskRef | None
```
