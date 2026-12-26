"""Tests the report table: newest record per key, all records, model warning."""

from agrag.chunking import Chunker
from benchmarks.harness.record import RunRecord
from benchmarks.harness.report import load_records, report
from benchmarks.harness.runner import RunOptions, run
from tests.unit.benchmarks.fakes import DOMAIN, Behaviour, make_environment


async def _record(
    tmp_path,
    *,
    model: str,
    created_at: str,
    chunk_size: int = 1000,
    judge: str = "judge",
    upstream: dict | None = None,
):
    env, _ = make_environment(
        tmp_path,
        Behaviour(),
        models={
            "agent": {"model_id": model, "provider": "p"},
            "judge": {"model_id": judge, "provider": "p", "temperature": 0.0},
            "extractor": {"model_id": model, "provider": "p"},
            "embedder": {"model": "e"},
        },
        chunking=Chunker(size=chunk_size),
    )
    record, _ = await run(
        "fake", DOMAIN, "lite", RunOptions(max_llm_calls=1000, max_tokens=10**6), env
    )
    record = record.model_copy(update={"created_at": created_at})
    if upstream is not None:
        record = record.model_copy(
            update={"dataset": record.dataset.model_copy(update={"upstream": upstream})}
        )
    return record


def _rows(table: str) -> list[str]:
    return [line for line in table.splitlines() if line.startswith("| fake")]


def _cells(table: str) -> list[dict[str, str]]:
    lines = table.splitlines()
    header = [cell.strip() for cell in lines[0].strip("|").split("|")]
    return [
        dict(
            zip(
                header,
                (cell.strip() for cell in line.strip("|").split("|")),
                strict=True,
            )
        )
        for line in _rows(table)
    ]


class TestReport:
    """Selection of records and warnings in the report table."""

    async def test_shows_the_newest_record_of_each_key(self, tmp_path):
        """Shows the newest record of each key."""
        old = await _record(tmp_path / "a", model="m", created_at="2026-01-01T00:00:00")
        new = await _record(tmp_path / "b", model="m", created_at="2026-02-01T00:00:00")

        rows = _rows(report([old, new]))

        assert len(rows) == 1
        assert "2026-02-01" in rows[0]

    async def test_all_lists_every_record(self, tmp_path):
        """All lists every record."""
        old = await _record(tmp_path / "a", model="m", created_at="2026-01-01T00:00:00")
        new = await _record(tmp_path / "b", model="m", created_at="2026-02-01T00:00:00")

        assert len(_rows(report([old, new], show_all=True))) == 2

    async def test_runs_at_other_chunking_are_kept_apart(self, tmp_path):
        """Runs at other chunking are kept apart."""
        first = await _record(
            tmp_path / "a", model="m", created_at="2026-01-01T00:00:00"
        )
        other = await _record(
            tmp_path / "b", model="m", created_at="2026-02-01T00:00:00", chunk_size=500
        )

        assert len(_rows(report([first, other]))) == 2

    async def test_warns_when_a_domain_has_runs_on_more_than_one_model(self, tmp_path):
        """Warns when a domain has runs on more than one model."""
        one = await _record(
            tmp_path / "a", model="m1", created_at="2026-01-01T00:00:00"
        )
        two = await _record(
            tmp_path / "b", model="m2", created_at="2026-02-01T00:00:00"
        )

        notes = [
            line
            for line in report([one, two]).splitlines()
            if line and not line.startswith("|")
        ]

        assert any("fake" in line and "2 model" in line for line in notes)

    async def test_loads_records_from_a_results_tree(self, tmp_path):
        """Loads records from a results tree."""
        record = await _record(tmp_path, model="m", created_at="2026-01-01T00:00:00")

        loaded = load_records(tmp_path / "results")

        assert [r.run_id for r in loaded] == [record.run_id]
        assert isinstance(loaded[0], RunRecord)

    async def test_shows_the_dataset_name_and_revision(self, tmp_path):
        """Shows the dataset name and its pinned revision."""
        record = await _record(
            tmp_path / "a",
            model="m",
            created_at="2026-01-01T00:00:00",
            upstream={"revision": "abc123def4567890"},
        )

        cell = _cells(report([record]))[0]

        assert cell["dataset"] == "fake"
        assert cell["revision"] == "abc123def456"

    async def test_keeps_dataset_revisions_apart(self, tmp_path):
        """Two revisions of the same dataset are different rows."""
        first = await _record(
            tmp_path / "a",
            model="m",
            created_at="2026-01-01T00:00:00",
            upstream={"revision": "abc123def4567890"},
        )
        other = await _record(
            tmp_path / "b",
            model="m",
            created_at="2026-02-01T00:00:00",
            upstream={"revision": "fedcba9876543210"},
        )

        assert len(_rows(report([first, other]))) == 2

    async def test_marks_a_run_whose_judge_is_the_agent_model(self, tmp_path):
        """The same model cell marks runs judged by the answering model."""
        self_judged = await _record(
            tmp_path / "a",
            model="m",
            judge="m",
            created_at="2026-01-01T00:00:00",
        )
        other_judged = await _record(
            tmp_path / "b",
            model="m",
            judge="other",
            created_at="2026-02-01T00:00:00",
        )

        cells = _cells(report([self_judged, other_judged]))

        assert {row["same model"] for row in cells} == {"yes", "no"}
