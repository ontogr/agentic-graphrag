---
title: agrag.agents.settings.AgentLLMSettings
sidebar_label: AgentLLMSettings
---

# `agrag.agents.settings.AgentLLMSettings` \{#agrag-agents-settings-AgentLLMSettings}

Bases: <code>BaseSettings</code>

LLM client config for the agent's own reasoning turns.

Follows the from_openai_compatible_env() convention of
ExtractionLLMSettings, because the agent's model and the extraction
model are configured the same way even though the agent calls its
model through LangChain, not BAML. Unlike ExtractionLLMSettings, it
has a flat `max_retries` field instead of a `RetryConfig`.

**Attributes:**

- [**clients**](#agrag-agents-settings-AgentLLMSettings-clients) (<code>list\[LLMClientConfig\]</code>) – The LLM client(s) to use. One element for a single
  provider; more than one composed per strategy through
  agent middleware.
- [**strategy**](#agrag-agents-settings-AgentLLMSettings-strategy) (<code>Literal['single', 'fallback', 'round_robin']</code>) – How to compose multiple clients. `"fallback"`
  tries the other clients in order when a model call fails;
  `"round_robin"` rotates across all clients per call.
  Ignored with one client.
- [**max_retries**](#agrag-agents-settings-AgentLLMSettings-max_retries) (<code>int | None</code>) – Retries of one agent model call after a failed attempt,
  such as HTTP 429 or a connection error. `None` keeps the
  provider library's default. Env: `AGENT_LLM_MAX_RETRIES`.

Env prefix: `AGENT_LLM_`.

**Functions:**

- [**from_openai_compatible_env**](#agrag-agents-settings-AgentLLMSettings-from_openai_compatible_env) – Build settings from OpenAI-compatible env vars.

## `clients` \{#agrag-agents-settings-AgentLLMSettings-clients}

```python
clients: list[LLMClientConfig]
```

## `from_openai_compatible_env` \{#agrag-agents-settings-AgentLLMSettings-from_openai_compatible_env}

```python
from_openai_compatible_env() -> AgentLLMSettings
```

Build settings from OpenAI-compatible env vars.

Loads `.env` first, then reads `AGENT_LLM_BASE_URL`,
`AGENT_LLM_API_KEY`, and `AGENT_LLM_MODEL_NAME`. When the
agent-specific variables are unset, the shared `LLM_*`
convenience variables used by the extraction role stand in, so
one `.env` can configure every LLM-backed role. A model name
must be configured.

**Returns:**

- <code>AgentLLMSettings</code> – AgentLLMSettings with one openai-generic client.

**Raises:**

- <code>ValueError</code> – Neither model environment variable is set.

## `max_retries` \{#agrag-agents-settings-AgentLLMSettings-max_retries}

```python
max_retries: int | None = Field(default=None, ge=0)
```

## `model_config` \{#agrag-agents-settings-AgentLLMSettings-model_config}

```python
model_config = SettingsConfigDict(env_prefix='AGENT_LLM_', env_file='.env', extra='ignore', hide_input_in_errors=True)
```

## `strategy` \{#agrag-agents-settings-AgentLLMSettings-strategy}

```python
strategy: Literal['single', 'fallback', 'round_robin'] = 'single'
```
