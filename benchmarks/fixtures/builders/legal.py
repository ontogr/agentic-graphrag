"""Build the Legal fixtures from the pinned LegalBench-RAG mirror.

Rebuilds the mini sample with the upstream rule (up to 194 questions per source,
ordered by a per-document seed), checks that every gold span reads back from its
document, then picks the lite and full questions and writes
``benchmarks/fixtures/legal/{lite,full}.json``.

Usage:
    uv run python -m benchmarks.fixtures.builders.legal
"""

import collections
import hashlib
import json
import random
import unicodedata
from collections.abc import Callable
from pathlib import Path
from typing import TypedDict

import tiktoken
from huggingface_hub import hf_hub_download

from benchmarks.datasets.legal import (
    BENCHMARK_FILES_SHA256,
    DATASET_NAME,
    REPO,
    REVISION,
    SOURCES,
    document_source,
)
from benchmarks.models import (
    BenchmarkQuestion,
    Corpus,
    CorpusDocument,
    CorpusManifest,
    Mode,
)


class _GoldSnippet(TypedDict):
    """One labeled span in the pinned upstream corpus."""

    file_path: str
    span: list[int]
    answer: str


class _UpstreamQuestion(TypedDict):
    """One upstream query and its gold snippets."""

    query: str
    snippets: list[_GoldSnippet]


_QuestionWithSource = tuple[str, _UpstreamQuestion]


FIXTURE_DIR = Path(__file__).resolve().parents[1] / "legal"
MINI_PER_SOURCE = 194
FULL_PER_SOURCE = 25
# Documents kept per source in the full set: most questions first, and for MAUD
# the shortest documents.
FULL_DOCUMENTS = {"privacy_qa": 2, "contractnli": 4, "cuad": 7, "maud": 2}
# Lite is two questions on one short privacy policy (2,024 tokens), small enough for
# a run of a few minutes: (source, document name, part of the query). One has a single
# gold span and one has two. Both are in the full set.
LITE = [
    ("privacy_qa", "Keep.txt", "do you keep and upload my activity"),
    ("privacy_qa", "Keep.txt", "will my workout data be given to anyone else"),
]
# The ten questions that the full sample is built around. The full set depends on
# this list, so do not change it. MAUD is left out because one MAUD document would
# be most of the ingest cost.
FULL_FORCED = [
    ("privacy_qa", "Viber Messenger.txt", "how is my data used?"),
    ("privacy_qa", "Viber Messenger.txt", "how long do you retain meta data?"),
    (
        "contractnli",
        "Kenway-NDA-Form-Blank.txt",
        "obligations of the Agreement may survive",
    ),
    (
        "contractnli",
        "Kenway-NDA-Form-Blank.txt",
        "required by law, regulation, or judic",
    ),
    ("cuad", "DUOSTECHNOLOGIESGROUP", "What is the governing law"),
    ("cuad", "DUOSTECHNOLOGIESGROUP", "Is there a non-compete clause"),
    (
        "cuad",
        "DUOSTECHNOLOGIESGROUP",
        "How is intellectual property ownership assigned",
    ),
    (
        "privacy_qa",
        "Viber Messenger.txt",
        "how is any information collected by viber shared",
    ),
    (
        "contractnli",
        "Kenway-NDA-Form-Blank.txt",
        "retain some Confidential Information even after",
    ),
    (
        "privacy_qa",
        "Viber Messenger.txt",
        "can i submit a request to have my data deleted",
    ),
]


def nfc(text: str) -> str:
    """Return the NFC form of a path."""
    return unicodedata.normalize("NFC", text)


def question_id(source: str, question: _UpstreamQuestion) -> str:
    """Return ``<source>:<sha1[:8]>`` of the query and its gold spans."""
    key = json.dumps([question["query"], [s["span"] for s in question["snippets"]]])
    return f"{source}:{hashlib.sha1(key.encode()).hexdigest()[:8]}"  # noqa: S324


def _hub(filename: str) -> Path:
    return Path(hf_hub_download(REPO, filename, repo_type="dataset", revision=REVISION))


def _load_mini() -> dict[str, list[_UpstreamQuestion]]:
    """Return the mini sample: up to 194 questions of each source."""
    questions_by_source: dict[str, list[_UpstreamQuestion]] = {}
    for source in SOURCES:
        questions: list[_UpstreamQuestion] = json.loads(
            _hub(f"benchmarks/{source}.json").read_text("utf-8")
        )["tests"]
        if len(questions) > MINI_PER_SOURCE:
            questions = sorted(
                questions,
                key=lambda question: (
                    random.seed(question["snippets"][0]["file_path"]),
                    random.random(),
                )[1],
            )[:MINI_PER_SOURCE]
        questions_by_source[source] = questions
    return questions_by_source


def _check_benchmark_files() -> None:
    digest = hashlib.sha256()
    for source in SOURCES:
        digest.update(_hub(f"benchmarks/{source}.json").read_bytes())
    if digest.hexdigest() != BENCHMARK_FILES_SHA256:
        raise SystemExit(f"benchmark files differ: {digest.hexdigest()}")


def _select(
    questions_by_source: dict[str, list[_UpstreamQuestion]],
    document_text: Callable[[str], str],
) -> tuple[list[_QuestionWithSource], list[_QuestionWithSource]]:
    """Return the lite and full picks as ``(source, question)`` pairs."""

    def select_questions(
        wanted: list[tuple[str, str, str]],
    ) -> list[_QuestionWithSource]:
        selected_questions: list[_QuestionWithSource] = []
        for source, document, needle in wanted:
            hits = [
                question
                for question in questions_by_source[source]
                if document in question["snippets"][0]["file_path"]
                and needle in question["query"]
            ]
            if not hits:
                raise SystemExit(f"no question for {(source, document, needle)}")
            selected_questions.append((source, hits[0]))
        return selected_questions

    lite = select_questions(LITE)
    forced_ids = {
        question_id(source, question)
        for source, question in select_questions(FULL_FORCED)
    }

    full: list[_QuestionWithSource] = []
    for source, questions in questions_by_source.items():
        per_document = collections.Counter(
            question["snippets"][0]["file_path"] for question in questions
        )
        if source == "maud":
            ordered = sorted(
                per_document, key=lambda path: (len(document_text(path)), path)
            )
        else:
            ordered = sorted(per_document, key=lambda path: (-per_document[path], path))
        keep = set(ordered[: FULL_DOCUMENTS[source]])
        seen: set[str] = set()
        pool = []
        for question in questions:
            if (
                question["snippets"][0]["file_path"] in keep
                and question["query"] not in seen
            ):
                seen.add(question["query"])
                pool.append(question)
        forced = [
            question for question in pool if question_id(source, question) in forced_ids
        ]
        rest = [
            question
            for question in pool
            if question_id(source, question) not in forced_ids
        ]
        random.Random(42).shuffle(rest)
        chosen = (forced + rest)[:FULL_PER_SOURCE]
        if len(chosen) != FULL_PER_SOURCE:
            raise SystemExit(f"{source}: only {len(chosen)} questions")
        full += [(source, question) for question in chosen]
    if not {question_id(source, question) for source, question in lite} <= {
        question_id(source, question) for source, question in full
    }:
        raise SystemExit("lite is not a subset of full")
    return lite, full


def _manifest(
    mode: Mode,
    selected_questions: list[_QuestionWithSource],
    corpus_sha256s: dict[str, str],
    document_text: Callable[[str], str],
    encoder: tiktoken.Encoding,
) -> CorpusManifest:
    paths = sorted(
        {
            nfc(question["snippets"][0]["file_path"])
            for _, question in selected_questions
        }
    )
    documents = [
        CorpusDocument(
            id=path,
            uri=path,
            sha256=corpus_sha256s[f"corpus/{path}"],
            source=document_source(path),
        )
        for path in paths
    ]
    n_tokens = sum(
        len(encoder.encode(document_text(path), disallowed_special=()))
        for path in paths
    )
    questions = [
        BenchmarkQuestion(
            id=question_id(source, question),
            corpus_id=f"legal-{mode}",
            messages=[{"role": "user", "content": question["query"]}],
            group=source,
            reference={
                "snippets": [
                    {
                        "uri": nfc(snippet["file_path"]),
                        "span": snippet["span"],
                        "answer": snippet["answer"],
                    }
                    for snippet in question["snippets"]
                ]
            },
        )
        for source, question in selected_questions
    ]
    return CorpusManifest(
        name=DATASET_NAME,
        domain="legal",
        mode=mode,
        upstream={
            "repo": REPO,
            "revision": REVISION,
            "benchmark_files_sha256": BENCHMARK_FILES_SHA256,
        },
        corpora=[
            Corpus(
                id=f"legal-{mode}",
                service=f"legal-{mode}",
                schema_name="legal",
                documents=documents,
                n_tokens=n_tokens,
            )
        ],
        questions=questions,
    )


def main() -> None:
    """Write both fixtures."""
    _check_benchmark_files()
    corpus_sha256s = {}
    for line in _hub("SHA256SUMS").read_text("utf-8").splitlines():
        digest, _, name = line.partition("  ")
        corpus_sha256s[nfc(name)] = digest
    texts: dict[str, str] = {}

    def document_text(path: str) -> str:
        path = nfc(path)
        if path not in texts:
            texts[path] = _hub(f"corpus/{path}").read_text(encoding="utf-8")
        return texts[path]

    questions_by_source = _load_mini()
    for questions in questions_by_source.values():
        for question in questions:
            for snippet in question["snippets"]:
                start, end = snippet["span"]
                if document_text(snippet["file_path"])[start:end] != snippet["answer"]:
                    raise SystemExit(f"span does not read back: {question['query']}")
    lite, full = _select(questions_by_source, document_text)
    encoder = tiktoken.get_encoding("cl100k_base")
    FIXTURE_DIR.mkdir(parents=True, exist_ok=True)
    selections: tuple[tuple[Mode, list[_QuestionWithSource]], ...] = (
        ("lite", lite),
        ("full", full),
    )
    for mode, selected_questions in selections:
        manifest = _manifest(
            mode, selected_questions, corpus_sha256s, document_text, encoder
        )
        path = FIXTURE_DIR / f"{mode}.json"
        path.write_text(
            json.dumps(manifest.model_dump(mode="json"), indent=1, ensure_ascii=False)
            + "\n",
            encoding="utf-8",
        )
        print(
            f"{mode}: {len(manifest.questions)} questions, "
            f"{len(manifest.corpora[0].documents)} documents, "
            f"{manifest.corpora[0].n_tokens} tokens"
        )


if __name__ == "__main__":
    main()
