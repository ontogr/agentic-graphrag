---
title: agrag.agents.tools.core.make_core_tools
sidebar_label: make_core_tools
---

# `agrag.agents.tools.core.make_core_tools` \{#agrag-agents-tools-core-make_core_tools}

```python
make_core_tools(*, run_state:RunState, task_name:str, history:ConversationHistory, decisions:DecisionTraces) -> list[BaseTool]
```

Bind history and decision tools to one trusted task scope and run.
