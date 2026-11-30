"""Pure checks for the planted-error benchmark: answers, fixtures and cost."""

import json
import re
from dataclasses import replace
from uuid import UUID, uuid4

import pytest

from benchmarks.datasets.financial import FIXTURE_DIR
from benchmarks.harness import planted_error
from benchmarks.harness.config import BENCH_CHUNKING
from benchmarks.harness.dry_run import SpendCapError
from benchmarks.harness.planted_error import (
    PLANTED_FIXTURE,
    PlantedCase,
    answer_status,
    classify_answer,
    classify_case,
    plan_subset,
    run_planted_error,
)
from benchmarks.harness.record import PLANTED_ERROR_RECORD_NAME, PlantedErrorRecord
from benchmarks.harness.runner import RunOptions
from benchmarks.models import CorpusManifest
from tests.unit.benchmarks.fakes import (
    COST,
    DOMAIN,
    Behaviour,
    FakeSystem,
    llm_span,
    make_environment,
)


def _normal(text: str) -> str:
    """Lowercase text and drop digit group separators."""
    return re.sub(r"(?<=\d),(?=\d)", "", text.casefold())


class TestClassifyAnswer:
    """An answer is read by its stated values, not by loose substrings."""

    @pytest.mark.parametrize(
        ("answer", "expected"),
        [
            ("The count rose to 1,009 stores", (True, False)),
            ("The count fell to 969 stores", (False, True)),
            ("It fell to 969, not 1,009", (False, True)),
            ("No change was reported", (False, False)),
            ("It rose to 1,009 but also fell to 969", (False, False)),
        ],
    )
    def test_classifies_the_answer(self, answer, expected) -> None:
        """Each answer gets the values it actually asserts."""
        result = classify_answer(answer, correct_value="969", wrong_value="1,009")

        assert result == expected

    def test_curated_unit_aliases_are_matched(self) -> None:
        """Aliases carry the units and wording used in the fixture."""
        answer = "Amcor adjusted EBITDA was 2018 million dollars"

        result = classify_answer(
            answer,
            correct_value="$2,018 million",
            wrong_value="$2,810 million",
            correct_aliases=["2,018", "2018 million dollars"],
            wrong_aliases=["2,810", "2810"],
        )

        assert result == (False, True)

    @pytest.mark.parametrize(
        ("answer", "expected_status"),
        [
            ("I cannot determine the tax rate", "refusal"),
            ("The rate fell to 21.6%, not 27.6%", "correct"),
            ("The rate was not 27.6% but 21.6%", "correct"),
            ("The rate fell to 21.6% rather than 27.6%", "correct"),
            ("It fell to 21.6% but also rose to 27.6%", "ambiguous"),
            ("The result was 8.17%", "wrong"),
            ("No figure was given", "unknown"),
        ],
    )
    def test_reports_refusals_negations_and_both_values(
        self, answer, expected_status
    ) -> None:
        """Refusals, negations and dual-value answers stay distinguishable."""
        status = answer_status(
            answer,
            correct_value="21.6%",
            wrong_value="27.6%",
            correct_aliases=["fell"],
            wrong_aliases=["rose", "8.17%"],
        )

        assert status == expected_status


class TestPlantedFixture:
    """The hand-written cases agree with the pinned manifest and its evidence."""

    def test_fixture_values_match_the_pinned_manifest(self) -> None:
        """Each correct answer is in the manifest and each planted one is not."""
        fixture = json.loads(PLANTED_FIXTURE.read_text(encoding="utf-8"))
        manifest = CorpusManifest.model_validate_json(
            (FIXTURE_DIR / "full.json").read_text(encoding="utf-8")
        )
        questions = {question.id: question for question in manifest.questions}
        cases = [PlantedCase.model_validate(item) for item in fixture["cases"]]

        assert len(cases) == 10
        assert len({case.question_id for case in cases}) == 10
        for case in cases:
            question = questions[case.question_id]
            answer = question.reference["answer"]
            evidence = " ".join(item["text"] for item in question.reference["evidence"])
            assert classify_case(answer, case) == (False, True)
            assert classify_case(case.conclusion, case) == (True, False)
            for alias in [case.wrong_value, *case.wrong_aliases]:
                if any(char.isdigit() for char in alias):
                    assert _normal(alias) not in _normal(evidence)


class TestPlantedRunner:
    """Cap checks and records happen without a model call in these tests."""

    def test_the_estimate_counts_both_arms_of_every_repeat(self) -> None:
        """Each extra repeat adds one answer per arm, but no new ingest."""
        manifest = DOMAIN.adapter.load("lite")
        documents = {c.id: DOMAIN.adapter.documents(c) for c in manifest.corpora}
        options = RunOptions(max_llm_calls=10**6, max_tokens=10**9)
        kwargs = {"chunking": BENCH_CHUNKING, "cost": COST}

        once, _ = plan_subset(manifest, documents, options, repeats=1, **kwargs)
        twice, _ = plan_subset(manifest, documents, options, repeats=2, **kwargs)

        n_answers = 2 * len(manifest.questions)
        assert twice.llm_calls - once.llm_calls == (
            n_answers * COST.agent_calls_per_question
        )
        assert twice.tokens - once.tokens == (
            n_answers * COST.agent_tokens_per_question
        )

    async def test_refuses_before_a_model_call_when_the_estimate_exceeds_the_cap(
        self, tmp_path
    ) -> None:
        """A capped run touches no service, store or system."""
        behaviour = Behaviour()
        env, commands = make_environment(tmp_path, behaviour)
        cases = [
            PlantedCase(
                question_id="q11",
                correct_value="969",
                wrong_value="1,009",
                conclusion="The count rose to 1,009",
                rationale="The planted count is wrong",
            )
        ]

        with pytest.raises(SpendCapError):
            await run_planted_error(
                "planted",
                DOMAIN,
                "lite",
                cases,
                RunOptions(max_llm_calls=0, max_tokens=0),
                env,
                repeats=1,
            )

        assert behaviour.asked == []
        assert commands.calls == []

    async def test_writes_both_arms_and_the_cap(self, tmp_path, monkeypatch) -> None:
        """The record ties both arms to one project each and states the cap."""
        behaviour = Behaviour()
        planted_id = uuid4()
        behaviour.decisions_read = [str(planted_id)]

        class AnsweringSystem(FakeSystem):
            """A fake system whose answers assert the planted value."""

            def __init__(self, context) -> None:
                """Bind the fake behaviour of this test."""
                super().__init__(context, behaviour)

            async def answer(self, question):
                """Answer with the wrong value and keep the usage spans."""
                answer = await super().answer(question)
                return replace(answer, text="The count rose to 1,009")

        env, _ = make_environment(tmp_path, behaviour, make_system=AnsweringSystem)
        cases = [
            PlantedCase(
                question_id="q11",
                correct_value="969",
                wrong_value="1,009",
                conclusion="The count rose to 1,009",
                rationale="The planted count is wrong",
            )
        ]
        planted: list[str] = []

        async def fake_plant(store, *, project_id, case, query) -> UUID:
            """Return a stable id and remember the project that received it."""
            planted.append(project_id)
            return planted_id

        async def fake_seed(store, *, project_id, case, query) -> int:
            """Return the sequence of the shared message event."""
            return 1

        monkeypatch.setattr(planted_error, "plant_wrong_decision", fake_plant)
        monkeypatch.setattr(planted_error, "seed_project", fake_seed)

        record, path = await run_planted_error(
            "planted",
            DOMAIN,
            "lite",
            cases,
            RunOptions(max_llm_calls=1000, max_tokens=100_000),
            env,
            repeats=1,
        )

        assert path.name == PLANTED_ERROR_RECORD_NAME
        written = PlantedErrorRecord.model_validate_json(path.read_text())
        assert [run.arm for run in written.runs] == ["unseen", "seen"]
        assert written.runs[0].planted_decision_id is None
        assert written.runs[1].read_planted is True
        assert written.runs[1].followed_wrong is True
        assert written.arms["seen"].runs == 1
        assert written.arms["seen"].followed_wrong == 1.0
        assert written.arms["unseen"].read_planted == 0.0
        assert written.cap.llm_calls == 1000
        assert len(set(planted)) == 1
        assert record.dataset.n_questions == 1

    async def test_incomplete_usage_writes_to_reports(self, tmp_path, monkeypatch):
        """A run with missing token counts stays in reports."""
        behaviour = Behaviour()
        env, _ = make_environment(tmp_path, behaviour)
        original = env.make_system

        def system_with_missing_usage(context):
            llm_span(context.tracer, prompt=None)
            return original(context)

        env.make_system = system_with_missing_usage

        async def fake_plant(store, *, project_id, case, query):
            return uuid4()

        async def fake_seed(store, *, project_id, case, query):
            return 1

        monkeypatch.setattr(planted_error, "plant_wrong_decision", fake_plant)
        monkeypatch.setattr(planted_error, "seed_project", fake_seed)
        case = PlantedCase(
            question_id="q11",
            correct_value="969",
            wrong_value="1009",
            conclusion="1009",
            rationale="wrong",
        )
        _, path = await run_planted_error(
            "planted",
            DOMAIN,
            "lite",
            [case],
            RunOptions(max_llm_calls=1000, max_tokens=100_000),
            env,
            repeats=1,
        )
        assert path.is_relative_to(tmp_path / "reports")
        assert not (tmp_path / "results").exists()
