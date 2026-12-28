---
title: agrag.agents.tools.core.note_conflict_reads
sidebar_label: note_conflict_reads
---

# `agrag.agents.tools.core.note_conflict_reads` \{#agrag-agents-tools-core-note_conflict_reads}

```python
note_conflict_reads(run_state:RunState, history:ConversationHistory, task_name:str, view:TaskView) -> bool
```

Give the task the document scope of the conflicts that its view shows.

**Returns:**

- <code>bool</code> – False when the scope was not recorded, so the conflicts must be withheld.
