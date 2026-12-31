---
title: agrag.agents
sidebar_position: 2
---


# `agrag.agents` \{#agrag-agents}

Agentic layer: one evidence agent over the graph, optionally run on a task.

`build_agent` is imported lazily because it needs the optional `agents`
extra. Importing this package does not require that extra.

**Modules:**

- [**build**](build/index.md) – Build the single evidence agent, which can run on a task.
- [**errors**](errors/index.md) – Errors raised by the agent layer.
- [**harness**](harness/index.md) – Process-global DeepAgents harness profile registration.
- [**middleware**](middleware/index.md) – Middleware for composing configured chat models and capturing task events.
- [**model**](model/index.md) – Translate LLMClientConfig into the matching LangChain chat model.
- [**prompts**](prompts/index.md) – The agent prompts: the reading rules of every run, and the task rules.
- [**result**](result/index.md) – Typed result returned after a task-scoped agent run.
- [**settings**](settings/index.md) – Env-backed LLM and loop config for the agent layer.
- [**tools**](tools/index.md) – Tools bound to one task run: evidence, navigation, task and decision tools.
- [**tracing**](tracing/index.md) – Per-run OpenInference tracing for agent runs.

**Classes:**

- [**AgentLLMSettings**](settings/AgentLLMSettings.md) – LLM client config for the agent's own reasoning turns.
- [**AgentMissingExtraError**](errors/AgentMissingExtraError.md) – Agent tracing needs a package extra that is not installed.
- [**AgentRunResult**](result/AgentRunResult.md) – Outcome, answer, evidence references and conversation for one run.
- [**AgentSettings**](settings/AgentSettings.md) – Configuration for the agent loop itself.

**Functions:**

- [**build_agent**](build/build_agent.md) – Build one agent bound to trusted document, history, and decision scopes.
