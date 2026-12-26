"""Tests for build_chat_model and build_model_middleware in agrag.agents.model.

Covers unsupported providers (aws-bedrock, vertex-ai, openai-responses,
azure-openai) raising UnsupportedAgentProviderError, parametrized over
provider names. Also covers build_model_middleware's strategy handling:
"single" and a single client never produce middleware, "fallback" tries the
next client when a call fails, and "round_robin" rotates over every client.
"""

from typing import Any, Literal, cast

import pytest
from langchain.agents.middleware import ModelRequest, ModelResponse
from langchain_openai import ChatOpenAI

from agrag.agents.model import (
    UnsupportedAgentProviderError,
    build_chat_model,
    build_model_middleware,
)
from agrag.llm.client_config import LLMClientConfig


class TestBuildChatModel:
    """build_chat_model translates LLMClientConfig to LangChain model."""

    @pytest.mark.parametrize("provider", ["openai", "openai-generic"])
    def test_preserves_configured_credential(self, provider: str) -> None:
        """The real LangChain model retains the configured credential."""
        config = LLMClientConfig(
            name="secured",
            provider=provider,
            model="test-model",
            api_key="local-test-credential",
        )

        model = build_chat_model(config)

        assert model.openai_api_key.get_secret_value() == "local-test-credential"

    @pytest.mark.parametrize(
        "provider",
        ["aws-bedrock", "vertex-ai", "openai-responses", "azure-openai"],
    )
    def test_raises_for_unsupported_providers(self, provider: str) -> None:
        """Unsupported providers raise UnsupportedAgentProviderError."""
        config = LLMClientConfig(
            name="test",
            provider=provider,
            model="test-model",  # type: ignore[arg-type]
        )
        with pytest.raises(UnsupportedAgentProviderError):
            build_chat_model(config)


class TestBuildModelMiddleware:
    """build_model_middleware composes extra clients per strategy."""

    @staticmethod
    def _clients(count: int) -> list[LLMClientConfig]:
        """Build count OpenAI client configs."""
        return [
            LLMClientConfig(
                name=f"client-{i}",
                provider="openai",
                model=f"model-{i}",
                api_key="test-key",
            )
            for i in range(count)
        ]

    @staticmethod
    def _request(model: Any) -> ModelRequest:
        """Build a minimal model request."""
        return ModelRequest(
            model=model,
            messages=[],
            system_message=None,
            tool_choice=None,
            tools=[],
            response_format=None,
            state={"messages": []},
            runtime=None,
            model_settings={},
        )

    @pytest.mark.parametrize(
        ("count", "strategy"),
        [
            pytest.param(2, "single", id="single-strategy"),
            pytest.param(1, "fallback", id="one-client-fallback"),
            pytest.param(1, "round_robin", id="one-client-round-robin"),
        ],
    )
    def test_nothing_to_compose_returns_no_middleware(
        self, count: int, strategy: Literal["single", "fallback", "round_robin"]
    ) -> None:
        """Strategy single, or one client, composes no middleware."""
        assert build_model_middleware(self._clients(count), strategy=strategy) == []

    async def test_fallback_tries_the_next_client_after_a_failure(self) -> None:
        """A failing primary model falls back to the other clients in order."""
        clients = self._clients(3)
        middleware = build_model_middleware(clients, strategy="fallback")
        seen: list[str] = []
        response = ModelResponse(result=[])

        async def handler(request: ModelRequest) -> ModelResponse:
            seen.append(cast(ChatOpenAI, request.model).model_name)
            if cast(ChatOpenAI, request.model).model_name != "model-2":
                raise RuntimeError("model call failed")
            return response

        result = await middleware[0].awrap_model_call(
            self._request(build_chat_model(clients[0])), handler
        )

        assert seen == ["model-0", "model-1", "model-2"]
        assert result is response

    async def test_round_robin_rotates_over_every_client(self) -> None:
        """Successive async model calls take each configured client in turn."""
        clients = self._clients(2)
        middleware = build_model_middleware(clients, strategy="round_robin")
        request = self._request(build_chat_model(clients[0]))
        seen: list[str] = []

        async def handler(request: ModelRequest) -> ModelResponse:
            seen.append(cast(ChatOpenAI, request.model).model_name)
            return ModelResponse(result=[])

        for _ in range(3):
            await middleware[0].awrap_model_call(request, handler)

        assert seen == ["model-0", "model-1", "model-0"]
