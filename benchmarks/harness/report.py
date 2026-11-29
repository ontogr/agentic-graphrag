"""The report: a Markdown table of committed records."""

from pathlib import Path
from typing import Any

from benchmarks.harness.record import RECORD_NAME, RESULTS_DIR, RunRecord


_COLUMNS = (
    "domain",
    "dataset",
    "revision",
    "mode",
    "agent model",
    "judge model",
    "same model",
    "chunking",
    "n",
    "scores",
    "LLM calls",
    "tokens",
    "code",
    "date",
)


def dataset_revision(upstream: dict[str, Any]) -> str:
    """Return the pinned revision of a dataset, or ``unpinned``.

    Reads ``revision`` or ``commit`` at the top level, or the ``revision`` of
    each entry under ``sources``. Values are cut to 12 characters. Distinct
    values are joined with commas.
    """
    values: list[str] = []
    for key in ("revision", "commit"):
        if key in upstream:
            values.append(str(upstream[key]))
    sources = upstream.get("sources")
    if isinstance(sources, dict):
        for source in sources.values():
            if isinstance(source, dict) and "revision" in source:
                values.append(str(source["revision"]))
    if not values:
        return "unpinned"
    return ", ".join(dict.fromkeys(value[:12] for value in values))


def load_records(results: Path = RESULTS_DIR) -> list[RunRecord]:
    """Read every committed record, oldest first."""
    records = [
        RunRecord.model_validate_json(path.read_text(encoding="utf-8"))
        for path in results.glob(f"*/*/{RECORD_NAME}")
    ]
    return sorted(records, key=lambda record: record.created_at)


def _key(record: RunRecord) -> tuple[str, ...]:
    """Group runs that are comparable: same dataset, mode, models and chunking."""
    return (
        record.domain,
        record.dataset.name,
        dataset_revision(record.dataset.upstream),
        record.mode,
        record.models["agent"]["model_id"],
        record.models["judge"]["model_id"],
        record.chunking.fingerprint,
    )


def _row(record: RunRecord) -> list[str]:
    scores = ", ".join(
        f"{name} {score.mean:.2f}"
        for name, score in sorted(record.scores.aggregate.items())
    )
    usage = record.usage
    agent = record.models["agent"]["model_id"]
    judge = record.models["judge"]["model_id"]
    return [
        record.domain,
        record.dataset.name,
        dataset_revision(record.dataset.upstream),
        record.mode,
        agent,
        judge,
        "yes" if agent == judge else "no",
        record.chunking.fingerprint[:8],
        str(record.dataset.n_questions),
        scores,
        str(usage.llm_calls),
        str(usage.input_tokens + usage.output_tokens),
        record.code.git_describe,
        record.created_at[:10],
    ]


def report(
    records: list[RunRecord], *, show_all: bool = False, domain: str | None = None
) -> str:
    """Render records as a Markdown table.

    Args:
        records: The records, oldest first.
        show_all: List every record. Without it, only the newest record of each
            domain, dataset, revision, mode, model pair and chunking.
        domain: Show only this domain.

    Returns:
        The table, with a warning for each domain with runs on more than one
        model and a footnote when a shown run judged its own model's answers.
    """
    if domain is not None:
        records = [record for record in records if record.domain == domain]
    shown = records if show_all else list({_key(r): r for r in records}.values())
    lines = [
        "| " + " | ".join(_COLUMNS) + " |",
        "|" + "---|" * len(_COLUMNS),
        *("| " + " | ".join(_row(record)) + " |" for record in shown),
    ]
    models: dict[str, set[tuple[str, str]]] = {}
    for record in shown:
        models.setdefault(record.domain, set()).add(
            (record.models["agent"]["model_id"], record.models["judge"]["model_id"])
        )
    lines.extend(
        f"\nWarning: {name} has runs on {len(found)} model pairs. "
        "Do not compare or average them."
        for name, found in sorted(models.items())
        if len(found) > 1
    )
    if any(
        record.models["agent"]["model_id"] == record.models["judge"]["model_id"]
        for record in shown
    ):
        lines.append(
            "\nSame model: the judge grades answers from the model that wrote "
            "them, so those scores may be high."
        )
    return "\n".join(lines)
