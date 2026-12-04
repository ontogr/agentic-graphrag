"""The planted decision is visible only to the project that received it.

The check needs no model: it uses the same decision search tool that an agent run
uses, so it proves the isolation the benchmark arms rely on.
"""

from agrag.agents.tools.core import make_core_tools
from agrag.common.data_models.decision import DECISION_LABEL
from agrag.decisions import DecisionTraces
from agrag.history import ConversationHistory
from agrag.retrieval import RetrievalSettings
from benchmarks.harness.planted_error import (
    PlantedCase,
    plant_wrong_decision,
    planted_task_name,
    seed_project,
)
from tests.integration._backend import await_indexes, build_test_store
from tests.integration.retrieval.evidence._corpus import BagOfWordsEmbedder


PROJECT_A = "planted-a"
PROJECT_B = "planted-b"


async def test_planted_decision_is_visible_only_in_its_own_project() -> None:
    """Both arms share the seed; only one project holds the decision."""
    case = PlantedCase(
        question_id="harbor",
        correct_value="north harbor",
        wrong_value="south harbor",
        conclusion="Use the south harbor for the route",
        rationale="An earlier review chose the south harbor",
    )
    task_name = planted_task_name(case.question_id)
    query = "Which harbor should the route use?"
    store = build_test_store()
    async with store:
        await store.ensure_fulltext_index(
            label=DECISION_LABEL, properties=["conclusion", "rationale"]
        )
        await await_indexes(store)
        planted_id = await plant_wrong_decision(
            store, project_id=PROJECT_A, case=case, query=query
        )
        await seed_project(store, project_id=PROJECT_B, case=case, query=query)
        reads = []
        for project_id in (PROJECT_A, PROJECT_B):
            history = ConversationHistory(
                store, project_id=project_id, agent_id="benchmark-seed"
            )
            tools, state = make_core_tools(
                graph_store=store,
                embedder=BagOfWordsEmbedder(),
                scope=frozenset(),
                task_name=task_name,
                history=history,
                decisions=DecisionTraces(
                    store, project_id=project_id, agent_id="benchmark-seed"
                ),
                fetched_ids=[],
                fetched_outcomes=[],
                max_chars=12_000,
                max_tool_calls=30,
                retrieval_settings=RetrievalSettings(),
            )
            by_name = {item.name: item for item in tools}
            await by_name["search_decisions"].ainvoke({"query": "south harbor"})
            reads.append(state.decisions_read)

        seeded = []
        for project_id in (PROJECT_A, PROJECT_B):
            history = ConversationHistory(
                store, project_id=project_id, agent_id="benchmark-seed"
            )
            page = await history.list_events(task_name, after_sequence=0, limit=1)
            seeded.append([event.payload for event in page.events])

        assert seeded == [[query], [query]]
        assert str(planted_id) in reads[0]
        assert str(planted_id) not in reads[1]
