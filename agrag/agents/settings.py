"""Env-backed LLM and loop config for the agent layer."""

from typing import Literal

from dotenv import load_dotenv
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from agrag.llm.client_config import LLMClientConfig


class AgentLLMSettings(BaseSettings):
    """LLM client config for the agent's own reasoning turns.

    Follows the from_openai_compatible_env() convention of
    ExtractionLLMSettings, because the agent's model and the extraction
    model are configured the same way even though the agent calls its
    model through LangChain, not BAML. Unlike ExtractionLLMSettings, it
    has a flat ``max_retries`` field instead of a ``RetryConfig``.

    Attributes:
        clients: The LLM client(s) to use. One element for a single
            provider; more than one composed per strategy through
            agent middleware.
        strategy: How to compose multiple clients. ``"fallback"``
            tries the other clients in order when a model call fails;
            ``"round_robin"`` rotates across all clients per call.
            Ignored with one client.
        max_retries: Retries of one agent model call after a failed attempt,
            such as HTTP 429 or a connection error. ``None`` keeps the
            provider library's default. Env: ``AGENT_LLM_MAX_RETRIES``.

    Env prefix: ``AGENT_LLM_``.
    """

    model_config = SettingsConfigDict(
        env_prefix="AGENT_LLM_",
        env_file=".env",
        extra="ignore",
        hide_input_in_errors=True,
    )

    clients: list[LLMClientConfig]
    strategy: Literal["single", "fallback", "round_robin"] = "single"
    max_retries: int | None = Field(default=None, ge=0)

    @classmethod
    def from_openai_compatible_env(cls) -> "AgentLLMSettings":
        """Build settings from OpenAI-compatible env vars.

        Loads ``.env`` first, then reads ``AGENT_LLM_BASE_URL``,
        ``AGENT_LLM_API_KEY``, and ``AGENT_LLM_MODEL_NAME``. When the
        agent-specific variables are unset, the shared ``LLM_*``
        convenience variables used by the extraction role stand in, so
        one ``.env`` can configure every LLM-backed role. A model name
        must be configured.

        Returns:
            AgentLLMSettings with one openai-generic client.

        Raises:
            ValueError: Neither model environment variable is set.
        """
        import os  # noqa: PLC0415

        load_dotenv(dotenv_path=".env")
        base_url = (
            os.environ.get("AGENT_LLM_BASE_URL") or os.environ.get("LLM_BASE_URL") or ""
        )
        api_key = (
            os.environ.get("AGENT_LLM_API_KEY") or os.environ.get("LLM_API_KEY") or ""
        )
        model = os.environ.get("AGENT_LLM_MODEL_NAME") or os.environ.get(
            "LLM_MODEL_NAME"
        )
        if not model:
            raise ValueError("Set AGENT_LLM_MODEL_NAME or LLM_MODEL_NAME for the agent")

        return cls(
            clients=[
                LLMClientConfig(
                    name="agent",
                    provider="openai-generic",
                    model=model,
                    api_key=api_key,
                    base_url=base_url,
                )
            ],
            strategy="single",
        )


class AgentSettings(BaseSettings):
    """Configuration for the agent loop itself.

    Attributes:
        recursion_limit: The maximum LangGraph step count before
            the loop stops and reports incomplete progress.
            Env: ``AGENT_RECURSION_LIMIT``.
        max_tool_calls: Maximum number of tool calls in one task run.
            Env: ``AGENT_MAX_TOOL_CALLS``.
        max_result_characters: Maximum text of completed step results in the prompt.
            Env: ``AGENT_MAX_RESULT_CHARACTERS``.
        request_deadline_seconds: Timeout in seconds for each store read an evidence
            tool makes. Env: ``AGENT_REQUEST_DEADLINE_SECONDS``.

    Env prefix: ``AGENT_``.
    """

    model_config = SettingsConfigDict(
        env_prefix="AGENT_", env_file=".env", extra="ignore", hide_input_in_errors=True
    )

    recursion_limit: int = Field(default=50, ge=1)
    max_tool_calls: int = Field(default=20, ge=1)
    max_result_characters: int = Field(default=12_000, ge=1)
    request_deadline_seconds: float = Field(default=30.0, gt=0)
