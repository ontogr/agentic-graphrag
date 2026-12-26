"""Integration tests for agent builds against real stores."""

import importlib.util
from typing import Any
from uuid import uuid4

import pytest
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.outputs import ChatGeneration, ChatResult

from agrag.agents.build import build_agent
from agrag.agents.settings import AgentLLMSettings
from agrag.common.data_models.graph_schema import EntityType, GraphSchema, RelationType
from agrag.llm.client_config import LLMClientConfig
from tests.integration._backend import build_test_store
from tests.integration._schema_fixtures import publish_fixture_schema
from tests.integration.retrieval.evidence._corpus import BagOfWordsEmbedder


neo4j_missing = importlib.util.find_spec("neo4j") is None
deepagents_missing = importlib.util.find_spec("deepagents") is None


class _RecordingModel(BaseChatModel):
    """Chat model that records its input and returns a structured answer."""

    seen: list[BaseMessage] = []

    @property
    def _llm_type(self) -> str:
        """Return the scripted model type."""
        return "recording"

    def bind_tools(self, tools: Any, **kwargs: Any) -> "_RecordingModel":
        """Accept the agent's tools."""
        return self

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: Any = None,
        run_manager: Any = None,
        **kwargs: Any,
    ) -> ChatResult:
        """Record the input and answer through the answer schema."""
        self.seen.extend(messages)
        call = {
            "name": "AgentAnswer",
            "args": {
                "answer": "done",
                "support_status": "insufficient_evidence",
                "citations": [],
            },
            "id": "final-answer",
        }
        return ChatResult(
            generations=[
                ChatGeneration(message=AIMessage(content="", tool_calls=[call]))
            ]
        )


@pytest.mark.skipif(neo4j_missing, reason="neo4j extra not installed")
@pytest.mark.skipif(deepagents_missing, reason="deepagents not installed")
class TestAgentBuildIntegration:
    """Agent build with a real store and a scripted model."""

    async def test_model_receives_the_declared_types(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The model input names every declared entity and relation type."""
        suffix = uuid4().hex[:8]
        person = f"Person_{suffix}"
        organization = f"Organization_{suffix}"
        schema = GraphSchema(
            name="agent-schema",
            version="1",
            entities=[
                EntityType(label=person, description="A person."),
                EntityType(label=organization, description="An organization."),
            ],
            relations=[
                RelationType(
                    label="WORKS_FOR",
                    description="A person works for an organization.",
                    patterns=[(person, organization)],
                )
            ],
        )
        model = _RecordingModel()
        monkeypatch.setattr(
            "agrag.agents.build.build_chat_model", lambda _config, **_: model
        )
        store = build_test_store()
        await store.connect()
        try:
            await publish_fixture_schema(store, schema)
            agent = build_agent(
                graph_store=store,
                embedder=BagOfWordsEmbedder(),
                scope=frozenset(),
                project_id=f"agent-integration-{suffix}",
                agent_id="integration-agent",
                llm_settings=AgentLLMSettings(
                    clients=[
                        LLMClientConfig(
                            name="agent",
                            provider="openai-generic",
                            model="unused-model",
                        )
                    ]
                ),
            )

            await agent.ainvoke(
                {
                    "task_name": f"declared-types-{suffix}",
                    "question": "Name the declared types.",
                }
            )
        finally:
            await store.close()

        received = "\n".join(str(message.content) for message in model.seen)
        for name in (person, organization, "WORKS_FOR"):
            assert name in received
