"""Score agrag answers on a folder of documents and questions.

The folder holds ``documents/`` and ``questions.jsonl``. Each line of the file is
a JSON object with ``question`` and ``answer``. The agent answers each question
on an embedded Relate graph, and DeepEval scores the answers with the judge set
by ``LOCAL_MODEL_*``. See ``examples/eval/README.md``.
"""

import argparse
import asyncio
import json
from pathlib import Path

from deepeval import evaluate
from deepeval.metrics import ContextualRecallMetric, FaithfulnessMetric, GEval
from deepeval.metrics.community import CitationFaithfulnessMetric
from deepeval.models import LocalModel
from deepeval.test_case import LLMTestCase, SingleTurnParams

from agrag.agents import AgentLLMSettings, AgentRunResult, build_agent
from agrag.embedding import build_embedder
from agrag.graphdb import build_graph_store
from agrag.ingestion import ExtractionSettings, Graph


def _read_case(question: str, reference: str, result: AgentRunResult) -> LLMTestCase:
    """The answer with every reply that the agent read."""
    return LLMTestCase(
        input=question,
        actual_output=_answer(result),
        expected_output=reference,
        retrieval_context=[
            message.content
            for message in result["messages"]
            if message.type == "tool" and message.name != "AgentAnswer"
        ],
    )


def _cited_case(question: str, result: AgentRunResult) -> LLMTestCase:
    """The answer with its cited documents, in the order of their numbers."""
    documents: dict[tuple[str | None, str | None], list[str]] = {}
    for source in result["citations"]:
        if source.text is None:
            continue
        key = (source.document_key, source.content_hash)
        documents.setdefault(key, []).append(source.text)
    return LLMTestCase(
        input=question,
        actual_output=_answer(result),
        retrieval_context=["\n\n".join(texts) for texts in documents.values()],
    )


def _answer(result: AgentRunResult) -> str:
    """The answer text without the generated Sources list."""
    return result["answer"].partition("\n\n### Sources\n\n")[0]


async def _answer_questions(
    dataset: Path,
) -> tuple[list[LLMTestCase], list[LLMTestCase]]:
    """Ingest the documents, answer each question and build the test cases.

    Returns:
        The cases for the read-evidence metrics, and the cases for the citation
        metric. A question without citations, or with an invalid citation, has
        no citation case.
    """
    questions = [
        json.loads(line)
        for line in (dataset / "questions.jsonl").read_text().splitlines()
        if line.strip()
    ]
    store = build_graph_store("relate")
    embedder = build_embedder("ibm-granite/granite-embedding-small-english-r2")
    graph = await Graph.open(
        schema="operations",
        graph_store=store,
        embedder=embedder,
        extraction_settings=ExtractionSettings(mode="gliner"),
    )
    read_cases: list[LLMTestCase] = []
    cited_cases: list[LLMTestCase] = []
    try:
        await graph.add(sources=dataset / "documents")
        llm_settings = AgentLLMSettings.from_openai_compatible_env()
        scope = frozenset(
            str(path) for path in (dataset / "documents").rglob("*") if path.is_file()
        )
        for index, item in enumerate(questions):
            # A new agent for each question keeps the run state apart.
            agent = build_agent(
                graph_store=store,
                embedder=embedder,
                scope=scope,
                project_id="answer-eval",
                agent_id="answer-eval-agent",
                llm_settings=llm_settings,
            )
            result = await agent.ainvoke(
                {"task_name": f"question-{index}", "question": item["question"]}
            )
            read_cases.append(_read_case(item["question"], item["answer"], result))
            if result["citations"] and not result["invalid_citations"]:
                cited_cases.append(_cited_case(item["question"], result))
    finally:
        await store.close()
    return read_cases, cited_cases


def main(dataset: Path) -> None:
    """Answer the questions, then print the DeepEval scores."""
    read_cases, cited_cases = asyncio.run(_answer_questions(dataset))
    # Reads LOCAL_MODEL_NAME, LOCAL_MODEL_BASE_URL and LOCAL_MODEL_API_KEY.
    judge = LocalModel()
    evaluate(
        read_cases,
        [
            GEval(
                name="Correctness",
                evaluation_steps=[
                    "Find facts in the actual output that contradict the expected "
                    "output. A contradiction lowers the score sharply.",
                    "Penalize the omission of details that the expected output states.",
                    "Do not penalize extra detail in the actual output that does "
                    "not contradict the expected output.",
                    "Treat numbers as equal when they agree after rounding to the "
                    "precision the expected output states and after unit "
                    "conversion. For example, $1.2 billion equals $1,200 million.",
                    "Accept vague wording and a differing opinion when the facts "
                    "agree.",
                ],
                evaluation_params=[
                    SingleTurnParams.INPUT,
                    SingleTurnParams.ACTUAL_OUTPUT,
                    SingleTurnParams.EXPECTED_OUTPUT,
                ],
                model=judge,
            ),
            FaithfulnessMetric(model=judge),
            ContextualRecallMetric(model=judge),
        ],
    )
    evaluate(cited_cases, [CitationFaithfulnessMetric(model=judge)])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--dataset",
        type=Path,
        required=True,
        help="Folder with documents/ and questions.jsonl",
    )
    main(parser.parse_args().dataset)
