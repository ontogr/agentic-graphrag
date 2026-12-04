"""Command line for benchmark runs, reports and extraction scoring."""

import argparse
import asyncio
import sys
from pathlib import Path
from typing import Any, NotRequired, TypedDict

from agrag.chunking import Chunker
from agrag.common.data_models.graph_schema import GraphSchema
from agrag.eval import ExtractionGold
from agrag.ingestion.extract import (
    BAMLExtractor,
    ExtractionSettings,
    Extractor,
    GlinerExtractor,
    LLMExtractor,
    load_extraction_llm_settings,
)
from benchmarks.datasets.base import DOMAINS
from benchmarks.datasets.healthcare_index import INDEX_PATH, build_index, check_index
from benchmarks.harness.config import BENCH_CHUNKING, COST_MODEL, RUN_LIMITS
from benchmarks.harness.dry_run import DryRun, SpendCapError
from benchmarks.harness.extraction import run_extraction
from benchmarks.harness.planted_error import (
    PLANTED_FIXTURE,
    PlantedFixture,
    run_planted_error,
)
from benchmarks.harness.record import ModelInfo, code_identity, sha256_file
from benchmarks.harness.report import load_records, report
from benchmarks.harness.runner import (
    RunEnvironment,
    RunOptions,
    RunRefusedError,
    SystemContext,
    make_plan,
    run,
)
from benchmarks.harness.services import SERVICE_PORTS, BenchSettings, Services
from benchmarks.systems.agrag import AgragSettings, AgragSystem


def _confirm(bound: DryRun) -> bool:
    """Ask on the terminal whether to start a full run."""
    if not sys.stdin.isatty():
        return False
    answer = input(
        f"Full run: up to {bound.llm_calls} LLM calls and {bound.tokens} tokens. "
        "Continue? [y/N] "
    )
    return answer.strip().lower() == "y"


def _environment(chunking: Chunker, domain: str, mode: str) -> RunEnvironment:
    """Build the agrag environment from the process environment."""
    limits = RUN_LIMITS.get((domain, mode))
    settings = AgragSettings.from_env(limits)
    agent = settings.agent.clients[0]
    judge = settings.judge
    extractor = settings.extraction.clients[0]
    embedder = AgragSystem.default_embedder_model()

    def make_system(context: SystemContext) -> AgragSystem:
        return AgragSystem(
            store=context.store,
            schema=context.schema,
            chunking=chunking,
            documents=context.documents,
            settings=settings,
            tracer=context.tracer,
        )

    return RunEnvironment(
        system_name="agrag",
        code=code_identity(),
        chunking=chunking,
        models={
            "agent": {"model_id": agent.model, "provider": agent.provider},
            "judge": {
                "model_id": judge.client.model,
                "provider": judge.client.provider,
                "temperature": judge.temperature,
            },
            "extractor": {"model_id": extractor.model, "provider": extractor.provider},
            "embedder": {"model": embedder},
        },
        agent_config={
            **settings.agent_loop.model_dump(),
            "max_llm_pairs": settings.max_llm_pairs,
        },
        make_system=make_system,
        make_judge=settings.make_judge,
        confirm=_confirm,
        trace_repo=BenchSettings().trace_repo,
        cost=limits.cost if limits else COST_MODEL,
        embedder_model=embedder,
    )


def _chunking(args: argparse.Namespace) -> Chunker:
    """Return the benchmark chunker, or one with the chunk size that was asked for."""
    if args.chunk_size is None:
        return BENCH_CHUNKING
    return Chunker(size=args.chunk_size)


def _build_index(*, check: bool) -> int:
    """Build the MedCorp search index, and check it against the fixtures if asked."""
    rows = build_index()
    print(f"index {INDEX_PATH}: {rows} passages")
    if not check:
        return 0
    rows, problems = check_index()
    for problem in problems:
        print(problem, file=sys.stderr)
    return 1 if problems else 0


def _lookup_domain(name: str):
    """Look up a registered domain or exit with the list of known ones."""
    if name not in DOMAINS:
        known = ", ".join(sorted(DOMAINS)) or "none yet"
        sys.exit(f"unknown domain {name!r}; registered domains: {known}")
    return DOMAINS[name]


def _options(args: argparse.Namespace) -> RunOptions:
    return RunOptions(
        concurrency=args.concurrency,
        question_timeout_s=args.question_timeout,
        max_llm_calls=args.max_llm_calls,
        max_tokens=args.max_tokens,
        yes=args.yes,
    )


def _positive_int(text: str) -> int:
    """Parse a command-line integer that must be at least one."""
    value = int(text)
    if value < 1:
        raise argparse.ArgumentTypeError(f"{text} is not a positive integer")
    return value


# KPI-EDGAR links a value to its KPI without a direction.
_KPI_EDGAR_SYMMETRIC_LABELS = frozenset({"RELATED_VALUE"})
_RECORDED_LLM_OPTIONS = frozenset(
    {"temperature", "top_p", "max_tokens", "seed", "reasoning_effort"}
)


class _RecordedRetry(TypedDict):
    """The backoff settings of an extraction LLM call."""

    max_retries: int
    delay_ms: int
    multiplier: float
    max_delay_ms: int
    timeout_ms: int
    request_timeout_ms: int


class _RecordedClient(TypedDict):
    """One extraction LLM client as the record names it."""

    provider: str
    model: str
    temperature: NotRequired[float | None]
    top_p: NotRequired[float | None]
    max_tokens: NotRequired[int | None]
    seed: NotRequired[int | None]
    reasoning_effort: NotRequired[str | None]


class _RecordedLLMSettings(TypedDict):
    """The extraction LLM settings that shape the extractor's output."""

    strategy: str
    retry: _RecordedRetry
    clients: list[_RecordedClient]


def _extraction_model(
    args: argparse.Namespace,
) -> tuple[Extractor | LLMExtractor, ModelInfo, _RecordedLLMSettings | dict[str, Any]]:
    """Build the extractor, its model identity and its recorded settings."""
    if args.extractor == "gliner":
        settings = ExtractionSettings()
        extractor = GlinerExtractor(settings=settings)
        model = ModelInfo(model_id=settings.model_name, provider="gliner")
        return extractor, model, settings.model_dump(mode="json")
    settings_llm = load_extraction_llm_settings()
    if settings_llm is None:
        raise SystemExit("no extraction LLM endpoint is configured")
    # Only the single strategy sends every call to clients[0]. The others can
    # reach any client, so the identity names all of them.
    active = (
        settings_llm.clients[:1]
        if settings_llm.strategy == "single"
        else settings_llm.clients
    )
    model = ModelInfo(
        model_id=", ".join(client.model for client in active),
        provider=", ".join(client.provider for client in active),
    )
    # Provider options can name private resources, so only generation
    # parameters are recorded, and credentials and endpoints never are.
    retry = settings_llm.retry
    recorded: _RecordedLLMSettings = {
        "strategy": settings_llm.strategy,
        "retry": {
            "max_retries": retry.max_retries,
            "delay_ms": retry.delay_ms,
            "multiplier": retry.multiplier,
            "max_delay_ms": retry.max_delay_ms,
            "timeout_ms": retry.timeout_ms,
            "request_timeout_ms": retry.request_timeout_ms,
        },
        "clients": [
            {
                "provider": item.provider,
                "model": item.model,
                **{
                    key: value
                    for key, value in item.options.items()
                    if key in _RECORDED_LLM_OPTIONS
                },
            }
            for item in settings_llm.clients
        ],
    }
    return BAMLExtractor(settings=settings_llm), model, recorded


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m benchmarks", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)

    def add_target(command: argparse.ArgumentParser) -> None:
        command.add_argument("domain")
        command.add_argument("--mode", choices=("lite", "full"), required=True)
        command.add_argument("--max-llm-calls", type=int)
        command.add_argument("--max-tokens", type=int)
        command.add_argument(
            "--chunk-size",
            type=_positive_int,
            help="Chunk size in tokens. The default is 1000 tokens.",
        )

    run_command = commands.add_parser("run", help="Ingest, answer, grade and record.")
    add_target(run_command)
    run_command.add_argument("--yes", action="store_true", help="Skip the prompt.")
    run_command.add_argument("--concurrency", type=_positive_int, default=2)
    run_command.add_argument("--question-timeout", type=float, default=900.0)
    add_target(commands.add_parser("dry-run", help="Bound the cost without a model."))
    report_command = commands.add_parser("report", help="Print committed records.")
    report_command.add_argument("--all", action="store_true")
    report_command.add_argument("--domain")
    clean = commands.add_parser("clean", help="Delete corpus graphs and volumes.")
    clean.add_argument("--corpus", help="The service name of one corpus.")
    healthcare = commands.add_parser("healthcare", help="Healthcare corpus tools.")
    healthcare_commands = healthcare.add_subparsers(dest="action", required=True)
    build_index = healthcare_commands.add_parser(
        "build-index", help="Build the MedCorp search index."
    )
    build_index.add_argument(
        "--check", action="store_true", help="Check the index against the fixtures."
    )
    extraction = commands.add_parser(
        "extraction", help="Score a labeled set with one extractor."
    )
    extraction.add_argument("fixture", help="Directory with the jsonl and schema.")
    extraction.add_argument("--extractor", choices=("gliner", "llm"), required=True)
    planted = commands.add_parser(
        "planted-error", help="Compare runs with and without a planted decision."
    )
    planted.add_argument(
        "fixture",
        nargs="?",
        default=str(PLANTED_FIXTURE),
        help="Directory or JSON file with the planted cases.",
    )
    planted.add_argument("--repeats", type=_positive_int, default=1)
    planted.add_argument("--max-llm-calls", type=int)
    planted.add_argument("--max-tokens", type=int)
    planted.add_argument(
        "--chunk-size",
        type=_positive_int,
        help="Chunk size in tokens. The default is 1000 tokens.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:  # noqa: PLR0911
    """Run the command line and return the exit code."""
    args = _parser().parse_args(argv)
    if args.command in ("report", "clean"):
        if args.command == "report":
            print(report(load_records(), show_all=args.all, domain=args.domain))
        else:
            services = Services()
            for service in [args.corpus] if args.corpus else sorted(SERVICE_PORTS):
                services.remove(service)
        return 0

    if args.command == "healthcare":
        return _build_index(check=args.check)

    if args.command == "planted-error":
        path = Path(args.fixture)
        fixture_path = path / "full-subset.json" if path.is_dir() else path
        planted = PlantedFixture.model_validate_json(
            fixture_path.read_text(encoding="utf-8")
        )
        domain = _lookup_domain(planted.domain)
        try:
            _, output = asyncio.run(
                run_planted_error(
                    planted.name,
                    domain,
                    planted.mode,
                    planted.cases,
                    RunOptions(
                        max_llm_calls=args.max_llm_calls, max_tokens=args.max_tokens
                    ),
                    _environment(_chunking(args), planted.domain, planted.mode),
                    repeats=args.repeats,
                    fixture=fixture_path,
                )
            )
        except (SpendCapError, RunRefusedError) as error:
            print(f"refused: {error}", file=sys.stderr)
            return 1
        print(f"wrote {output}")
        return 0

    if args.command == "extraction":
        fixture = Path(args.fixture)
        items_path = fixture / "kpi_edgar_test_slice.jsonl"
        lines = items_path.read_text(encoding="utf-8").splitlines()
        items = [
            ExtractionGold.model_validate_json(line) for line in lines if line.strip()
        ]
        schema = GraphSchema.model_validate_json(
            (fixture / "schema.json").read_text(encoding="utf-8")
        )
        extractor, extractor_model, extractor_settings = _extraction_model(args)
        _, path = asyncio.run(
            run_extraction(
                fixture.name,
                extractor,
                extractor_model,
                items,
                schema,
                dataset_sha256=sha256_file(items_path),
                code=code_identity(),
                extractor_settings=extractor_settings,
                symmetric_labels=_KPI_EDGAR_SYMMETRIC_LABELS,
            )
        )
        print(f"wrote {path}")
        return 0

    domain = _lookup_domain(args.domain)
    try:
        limits = RUN_LIMITS.get((args.domain, args.mode))
        if args.command == "dry-run":
            options = RunOptions(
                max_llm_calls=args.max_llm_calls, max_tokens=args.max_tokens
            )
            plan = make_plan(
                args.domain,
                domain,
                args.mode,
                options,
                chunking=_chunking(args),
                cost=limits.cost if limits else COST_MODEL,
            )
            print(
                f"chunks {plan.bound.chunks}\n"
                f"LLM calls (estimate) {plan.bound.llm_calls}\n"
                f"tokens (estimate) {plan.bound.tokens}\n"
                f"cap {plan.cap.llm_calls} calls, {plan.cap.tokens} tokens"
            )
            return 0
        record, path = asyncio.run(
            run(
                args.domain,
                domain,
                args.mode,
                _options(args),
                _environment(_chunking(args), args.domain, args.mode),
            )
        )
    except (SpendCapError, RunRefusedError) as error:
        print(f"refused: {error}", file=sys.stderr)
        return 1
    print(f"wrote {path}")
    if not record.lands_in_results:
        print("not committed: the tree is dirty or usage is incomplete")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
