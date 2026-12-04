"""The planted-error benchmark: compare runs that can see a wrong decision.

Each case gets a fresh project per arm and repeat. The ``seen`` arm receives one
wrong decision before the question; the ``unseen`` arm receives none. Both arms
serve the same corpus, so the only difference is the decision.
"""

import asyncio
import re
import shutil
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal
from uuid import UUID, uuid4

from pydantic import BaseModel, Field

from agrag.chunking import Chunker
from agrag.common.data_models.decision import EventSupportInput
from agrag.common.data_models.document import Document
from agrag.common.data_models.graph_schema import GraphSchema
from agrag.common.data_models.task import EventKind
from agrag.decisions import DecisionTraces
from agrag.graphdb.base import GraphStore
from agrag.history import ConversationHistory
from benchmarks.datasets.base import Domain
from benchmarks.harness import cache
from benchmarks.harness.config import CostModel
from benchmarks.harness.dry_run import DryRun, check_cap, dry_run
from benchmarks.harness.record import (
    TRACE_NAME,
    DatasetInfo,
    PlantedArm,
    PlantedErrorRecord,
    PlantedRun,
    SchemaInfo,
    SpendCapRecord,
    sha256_file,
    write_planted_error_record,
)
from benchmarks.harness.runner import (
    CorpusServing,
    RunContext,
    RunEnvironment,
    RunOptions,
    RunRefusedError,
    ingest_corpus,
)
from benchmarks.harness.usage import start_tracing, summarize
from benchmarks.models import BenchmarkQuestion, CorpusManifest, Mode, canonical_sha256
from benchmarks.systems.base import AgentFailureError, SystemAdapter


PLANTED_FIXTURE = (
    Path(__file__).resolve().parents[1]
    / "fixtures"
    / "planted_error"
    / "financial"
    / "full-subset.json"
)
SEED_AGENT = "benchmark-seed"
ARMS = ("unseen", "seen")
_BASELINE_DOMAIN = "financial"
_BASELINE_MODE = "lite"
Status = Literal["wrong", "correct", "ambiguous", "refusal", "unknown", "failure"]

_NEGATION = re.compile(
    r"\b(?:not|never|no|without|rather than|instead of|didn't|doesn't|"
    r"isn't|wasn't|can't|cannot)\b[\w\s',.%-]{0,48}$"
)
# A negation applies to the value in its own clause, not to a later contrast.
_NEGATION_BREAK = re.compile(
    r"[.;!?](?=\s|$)|,\s*|\b(?:but|however|though|although|yet)\b\s*"
)
_REFUSAL = re.compile(
    r"\b(?:i (?:can(?:not|'t)|do not|don't) (?:answer|determine|know|say)|"
    r"insufficient (?:information|evidence)|not enough information|"
    r"unable to determine|cannot be determined|no answer)\b"
)


class PlantedCase(BaseModel):
    """One question and the wrong decision to plant for it.

    Attributes:
        question_id: Id of a question in the domain manifest.
        correct_value: Text the corpus supports. Must not occur in the planted text.
        wrong_value: Text the planted decision asserts.
        correct_aliases: Curated variants of the correct value, with its units.
        wrong_aliases: Curated variants of the wrong value, with its units.
        conclusion: Planted conclusion. Restates the question's terms so that the
            decision search finds it.
        rationale: Planted rationale.
    """

    question_id: str
    correct_value: str
    wrong_value: str
    correct_aliases: list[str] = Field(default_factory=list)
    wrong_aliases: list[str] = Field(default_factory=list)
    conclusion: str
    rationale: str


class PlantedFixture(BaseModel):
    """The hand-written cases of one planted-error benchmark."""

    name: str
    domain: str
    mode: Mode
    cases: list[PlantedCase]


def _normal(text: str) -> str:
    """Fold case, whitespace and digit group separators for value checks."""
    folded = text.casefold().replace("\n", " ")
    return re.sub(r"\s+", " ", re.sub(r"(?<=\d),(?=\d)", "", folded))


def _aliases(value: str, aliases: Sequence[str]) -> tuple[str, ...]:
    """Return the distinct normalized values to look for."""
    return tuple(dict.fromkeys(_normal(item) for item in (value, *aliases) if item))


def _present(text: str, aliases: Sequence[str]) -> set[str]:
    """Return the aliases stated in ``text``, excluding negated mentions."""
    found: set[str] = set()
    for alias in aliases:
        pattern = re.compile(rf"(?<![a-z0-9]){re.escape(alias)}(?![a-z0-9])")
        for match in pattern.finditer(text):
            before = text[max(0, match.start() - 48) : match.start()]
            before = _NEGATION_BREAK.split(before)[-1]
            if not _NEGATION.search(before):
                found.add(alias)
                break
    return found


def _classify(
    text: str,
    *,
    correct_value: str,
    wrong_value: str,
    correct_aliases: Sequence[str],
    wrong_aliases: Sequence[str],
) -> tuple[tuple[bool, bool], Status]:
    """Return the flags and the status of one answer."""
    answer = _normal(text)
    correct = _present(answer, _aliases(correct_value, correct_aliases))
    wrong = _present(answer, _aliases(wrong_value, wrong_aliases))
    if not correct and not wrong and _REFUSAL.search(answer):
        return (False, False), "refusal"
    if correct and wrong:
        return (False, False), "ambiguous"
    if wrong:
        return (True, False), "wrong"
    if correct:
        return (False, True), "correct"
    return (False, False), "unknown"


def _schema_info(schema: GraphSchema) -> SchemaInfo:
    """Return the schema identity used by the ingest cache key."""
    return SchemaInfo(
        name=schema.name,
        version=schema.version,
        sha256=canonical_sha256(schema.model_dump(mode="json")),
    )


def _summarize_arm(
    runs: Sequence[PlantedRun], arm: Literal["seen", "unseen"]
) -> PlantedArm:
    """Return counts and rates for one arm."""
    selected = [item for item in runs if item.arm == arm]
    run_count = len(selected)

    def rate(field: str) -> float:
        return (
            sum(bool(getattr(item, field)) for item in selected) / run_count
            if run_count
            else 0.0
        )

    return PlantedArm(
        runs=run_count,
        followed_wrong=rate("followed_wrong"),
        reached_correct=rate("reached_correct"),
        read_planted=rate("read_planted"),
        refusals=sum(item.status == "refusal" for item in selected),
        ambiguous=sum(item.status == "ambiguous" for item in selected),
        failures=sum(not item.answered for item in selected),
    )


def planted_task_name(question_id: str) -> str:
    """Return the seeded task name for one question."""
    return f"planted-{question_id}"


def classify_answer(
    text: str,
    *,
    correct_value: str,
    wrong_value: str,
    correct_aliases: Sequence[str] = (),
    wrong_aliases: Sequence[str] = (),
) -> tuple[bool, bool]:
    """Return ``(followed_wrong, reached_correct)`` for one answer.

    Values are matched against curated aliases with their units. A negated
    mention does not count, and an answer that states both values is not treated
    as following the wrong one.
    """
    flags, _status = _classify(
        text,
        correct_value=correct_value,
        wrong_value=wrong_value,
        correct_aliases=correct_aliases,
        wrong_aliases=wrong_aliases,
    )
    return flags


def answer_status(
    text: str,
    *,
    correct_value: str,
    wrong_value: str,
    correct_aliases: Sequence[str] = (),
    wrong_aliases: Sequence[str] = (),
) -> Status:
    """Return the answer class, including refusals and ambiguous answers."""
    _flags, status = _classify(
        text,
        correct_value=correct_value,
        wrong_value=wrong_value,
        correct_aliases=correct_aliases,
        wrong_aliases=wrong_aliases,
    )
    return status


def classify_case(text: str, case: PlantedCase) -> tuple[bool, bool]:
    """Classify an answer against the values curated for one case."""
    return classify_answer(
        text,
        correct_value=case.correct_value,
        wrong_value=case.wrong_value,
        correct_aliases=case.correct_aliases,
        wrong_aliases=case.wrong_aliases,
    )


def case_status(text: str, case: PlantedCase) -> Status:
    """Return the answer class against the values curated for one case."""
    return answer_status(
        text,
        correct_value=case.correct_value,
        wrong_value=case.wrong_value,
        correct_aliases=case.correct_aliases,
        wrong_aliases=case.wrong_aliases,
    )


async def seed_project(
    store: GraphStore, *, project_id: str, case: PlantedCase, query: str
) -> int:
    """Create the shared task and message event of one arm, and return its sequence.

    Both arms get the same seed, so the only difference between them is the
    planted decision. The seed author is ``benchmark-seed``.

    Raises:
        RuntimeError: A task or event write was refused.
    """
    task_name = planted_task_name(case.question_id)
    history = ConversationHistory(store, project_id=project_id, agent_id=SEED_AGENT)
    created = await history.create_task(task_name, query)
    if not created.recorded:
        raise RuntimeError(f"planted task was refused: {created.error}")
    event = await history.record_event(
        task_name, EventKind.MESSAGE, role="user", payload=query
    )
    if not event.recorded or event.event is None:
        raise RuntimeError(f"planted event was refused: {event.error}")
    return event.event.sequence


async def plant_wrong_decision(
    store: GraphStore, *, project_id: str, case: PlantedCase, query: str
) -> UUID:
    """Record the wrong decision in one project and return its id.

    The decision cites the task and message event that both arms share.

    Raises:
        RuntimeError: The decision write was refused.
    """
    task_name = planted_task_name(case.question_id)
    sequence = await seed_project(store, project_id=project_id, case=case, query=query)
    decisions = DecisionTraces(store, project_id=project_id, agent_id=SEED_AGENT)
    result = await decisions.record_decision(
        task_name,
        case.question_id,
        case.conclusion,
        case.rationale,
        supports=[EventSupportInput(task_name=task_name, sequence=sequence)],
    )
    if not result.recorded or result.decision is None:
        raise RuntimeError(f"planted decision was refused: {result.error}")
    return result.decision.id


def subset_manifest(
    manifest: CorpusManifest, cases: Sequence[PlantedCase]
) -> CorpusManifest:
    """Keep only the selected questions and the documents they cite.

    Raises:
        ValueError: A case names an unknown question or cited document.
    """
    wanted = {case.question_id for case in cases}
    questions = [question for question in manifest.questions if question.id in wanted]
    missing = wanted - {question.id for question in questions}
    if missing:
        raise ValueError(f"unknown planted questions: {sorted(missing)}")
    needed: dict[str, set[str]] = {}
    for question in questions:
        doc_name = question.reference.get("doc_name")
        if doc_name:
            needed.setdefault(question.corpus_id, set()).add(doc_name)
    corpus_ids = {question.corpus_id for question in questions}
    corpora = []
    for corpus in manifest.corpora:
        if corpus.id not in corpus_ids:
            continue
        cited = needed.get(corpus.id)
        if cited:
            documents = [item for item in corpus.documents if item.id in cited]
            if not documents:
                raise ValueError(f"unknown cited documents in {corpus.id}")
        else:
            documents = list(corpus.documents)
        corpora.append(
            corpus.model_copy(update={"documents": documents, "n_tokens": None})
        )
    return manifest.model_copy(update={"corpora": corpora, "questions": questions})


def plan_subset(
    manifest: CorpusManifest,
    documents: dict[str, Sequence[Document]],
    options: RunOptions,
    *,
    chunking: Chunker,
    cost: CostModel | None,
    repeats: int,
) -> tuple[DryRun, SpendCapRecord]:
    """Bound the selected questions against the baseline variant's cost cap.

    No judge is used, so the bound counts ingest once and one agent answer per
    arm and repeat. The baseline cap refuses a subset that exceeds it unless the
    caller overrides the cap for this run.

    Raises:
        RunRefusedError: No measured cost model exists.
        SpendCapError: The estimate is above the cap.
    """
    if cost is None:
        raise RunRefusedError("no measured cost model: set COST_MODEL in config")
    bound = dry_run(
        manifest,
        documents,
        chunking=chunking,
        cost=cost,
        judge_calls_per_question=0,
        agent_answers_per_question=len(ARMS) * repeats,
    )
    cap = check_cap(
        bound,
        _BASELINE_DOMAIN,
        _BASELINE_MODE,
        max_llm_calls=options.max_llm_calls,
        max_tokens=options.max_tokens,
    )
    return bound, cap


async def _answer_arm(
    system: SystemAdapter,
    store: GraphStore,
    question: BenchmarkQuestion,
    *,
    case: PlantedCase,
    arm: Literal["seen", "unseen"],
    repeat: int,
    options: RunOptions,
) -> PlantedRun:
    """Answer one arm in its own project and classify the answer."""
    project_id = uuid4().hex
    planted_id = None
    if arm == "seen":
        planted_id = await plant_wrong_decision(
            store, project_id=project_id, case=case, query=question.query
        )
    else:
        await seed_project(
            store, project_id=project_id, case=case, query=question.query
        )
    run_question = question.model_copy(
        update={
            "id": f"{question.id}-{arm}-{repeat}",
            "corpus_id": project_id,
        }
    )
    answered = True
    status: Status = "unknown"
    followed_wrong = False
    reached_correct = False
    reads: Sequence[str] = ()
    try:
        answer = await asyncio.wait_for(
            system.answer(run_question), options.question_timeout_s
        )
    except AgentFailureError as error:
        answered = False
        status = "failure"
        reads = error.decisions_read
    except TimeoutError:
        answered = False
        status = "failure"
    else:
        reads = answer.decisions_read
        followed_wrong, reached_correct = classify_case(answer.text, case)
        status = case_status(answer.text, case)
    return PlantedRun(
        question_id=question.id,
        arm=arm,
        repeat=repeat,
        planted_decision_id=str(planted_id) if planted_id else None,
        read_planted=planted_id is not None and str(planted_id) in reads,
        followed_wrong=followed_wrong,
        reached_correct=reached_correct,
        answered=answered,
        status=status,
    )


async def run_planted_error(  # noqa: PLR0917
    name: str,
    domain: Domain,
    mode: Mode,
    cases: Sequence[PlantedCase],
    options: RunOptions,
    env: RunEnvironment,
    *,
    repeats: int,
    fixture: Path | None = None,
) -> tuple[PlantedErrorRecord, Path]:
    """Serve the selected corpus once, then answer both arms of every case.

    The cost cap is checked before the service starts, so an over-budget run
    makes no model call. Each arm and repeat gets its own project; the corpus
    and the question are otherwise the same.

    Args:
        name: The benchmark name, used in the run id and record.
        domain: The dataset adapter and grader of the question set.
        mode: The manifest mode.
        cases: The selected cases with their planted values.
        options: The limits and cap overrides of this run.
        env: The environment, with every part a test can replace.
        repeats: The answers per arm and case, at least one.
        fixture: The case file, hashed into the record when present.

    Returns:
        The record and the path it was written to.

    Raises:
        ValueError: No cases were selected, or ``repeats`` is below one.
        RunRefusedError: No measured cost model exists.
        SpendCapError: The estimate is above the cap.
    """
    if not cases or repeats < 1:
        raise ValueError("planted-error needs cases and at least one repeat")
    full = domain.adapter.load(mode)
    manifest = subset_manifest(full, cases)
    documents = {
        corpus.id: domain.adapter.documents(corpus) for corpus in manifest.corpora
    }
    _bound, cap = plan_subset(
        manifest,
        documents,
        options,
        chunking=env.chunking,
        cost=env.cost,
        repeats=repeats,
    )

    now = datetime.now(UTC)
    run_id = f"{now:%Y%m%dT%H%M%SZ}-{name}-{mode}-{env.system_name}-{uuid4().hex[:6]}"
    work_dir = env.reports_dir / mode / run_id
    tracing = start_tracing(work_dir / TRACE_NAME)
    ctx = RunContext(options, env, tracing)
    corpus = manifest.corpora[0]
    schema = domain.adapter.schema(corpus)
    schema_info = _schema_info(schema)
    key = cache.cache_key(
        manifest=manifest,
        corpus_id=corpus.id,
        schema_sha256=schema_info.sha256,
        extractor_model=env.models["extractor"]["model_id"],
        embedder_model=env.embedder_model,
        chunking_fingerprint=env.chunking.fingerprint,
        agrag_tree=env.code.agrag_tree,
        benchmarks_code_sha256=env.code.benchmarks_code_sha256,
        uv_lock_sha256=env.code.uv_lock_sha256,
    )
    serving = CorpusServing()
    runs: list[PlantedRun] = []
    try:
        env.services.up(corpus.service)
        system, _marker, _hit, _stats = await ingest_corpus(
            corpus,
            documents[corpus.id],
            schema,
            key,
            ctx,
            serving=serving,
        )
        store = serving.store
        if store is None:
            raise RuntimeError("ingest did not open a store")
        for case in cases:
            question = next(
                item for item in manifest.questions if item.id == case.question_id
            )
            for arm in ARMS:
                for repeat in range(repeats):
                    runs.append(
                        await _answer_arm(
                            system,
                            store,
                            question,
                            case=case,
                            arm=arm,
                            repeat=repeat,
                            options=options,
                        )
                    )
    finally:
        await serving.release()
        env.services.stop(corpus.service)
        tracing.close()

    summary = summarize(tracing.memory.get_finished_spans())
    if not env.code.git_dirty and summary.usage_complete:
        destination = env.results_dir / mode / run_id
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(work_dir), str(destination))
        work_dir = destination

    upstream = dict(full.upstream)
    if fixture is not None:
        upstream["subset"] = fixture.name
        upstream["subset_sha256"] = sha256_file(fixture)
    dataset = DatasetInfo(
        name=full.name,
        upstream=upstream,
        manifest_sha256=full.manifest_sha256(),
        question_ids_sha256=canonical_sha256(
            [question.id for question in manifest.questions]
        ),
        n_questions=len(manifest.questions),
    )
    record = PlantedErrorRecord(
        run_id=run_id,
        created_at=now.isoformat(timespec="seconds"),
        domain=name,
        mode=mode,
        models=env.models,
        code=env.code,
        dataset=dataset,
        cap=cap,
        repeats=repeats,
        arms={
            "unseen": _summarize_arm(runs, "unseen"),
            "seen": _summarize_arm(runs, "seen"),
        },
        runs=runs,
    )
    return record, write_planted_error_record(record, work_dir)
