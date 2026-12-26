"""A stand-in for the server's model that answers questions about names."""

import json
from collections.abc import Callable
from dataclasses import dataclass
from typing import cast

import pytest

from agrag.llm import baml_client


Sort = Callable[[list[dict[str, object]]], list[list[int]]]
"""Sorts the cards of one question into groups of card numbers."""


@dataclass
class _SortReply:
    """One sorted question in the shape the BAML client returns."""

    item_id: str
    groups: list[list[int]]
    uncertain: list[int]


@dataclass
class _SameReply:
    """One answer to a re-evaluation in the shape the BAML client returns."""

    question_id: str
    same: list[int]


class FakeServerModel:
    """Stands in for the generated BAML client.

    Attributes:
        fail: When true, every call raises.
        asked: The ids of the questions the model was asked, in order.
    """

    def __init__(self, sort: Sort) -> None:
        """Answer each question with the groups that ``sort`` returns."""
        self._sort = sort
        self.fail = False
        self.asked: list[str] = []

    async def SortMentions(  # noqa: N802
        self, rules: str, questions: list[dict[str, object]], options: object
    ) -> list[_SortReply]:
        """Sort the cards of every question."""
        if self.fail:
            raise RuntimeError("model unavailable")
        self.asked.extend(str(question["item_id"]) for question in questions)
        return [
            _SortReply(
                item_id=str(question["item_id"]),
                groups=self._sort(cast(list[dict[str, object]], question["mentions"])),
                uncertain=[],
            )
            for question in questions
        ]

    async def SelectSameEntities(  # noqa: N802
        self, inputs: list[dict[str, object]], descriptions: object, options: object
    ) -> list[_SameReply]:
        """Answer every re-evaluation with its first candidate."""
        if self.fail:
            raise RuntimeError("model unavailable")
        self.asked.extend(str(item["question_id"]) for item in inputs)
        return [
            _SameReply(question_id=str(item["question_id"]), same=[1])
            for item in inputs
        ]


def keep_apart(cards: list[dict[str, object]]) -> list[list[int]]:
    """Sort every card into a group of its own."""
    return [[cast(int, card["number"])] for card in cards]


def join_first_two(cards: list[dict[str, object]]) -> list[list[int]]:
    """Join the first two cards and keep the others apart."""
    first, second, *others = keep_apart(cards)
    return [first + second, *others]


def join_marked(marker: str) -> Sort:
    """Join the cards whose name contains ``marker`` and keep the others apart."""

    def sort(cards: list[dict[str, object]]) -> list[list[int]]:
        marked = [card for card in cards if marker in str(card["name"])]
        others = [card for card in cards if marker not in str(card["name"])]
        joined = [cast(int, card["number"]) for card in marked]
        return [*([joined] if joined else []), *keep_apart(others)]

    return sort


def configure_server_model(
    monkeypatch: pytest.MonkeyPatch, sort: Sort
) -> FakeServerModel:
    """Configure a server LLM whose answers come from ``sort``.

    Args:
        monkeypatch: The test's monkeypatch; the change is undone with the test.
        sort: Sorts the cards of each question.
    """
    monkeypatch.setenv(
        "EXTRACTION_LLM_CLIENTS",
        json.dumps(
            [
                {
                    "name": "dummy",
                    "provider": "openai-generic",
                    "model": "dummy-model",
                    "base_url": "http://127.0.0.1:9/v1",
                    "api_key": "dummy",
                }
            ]
        ),
    )
    model = FakeServerModel(sort)
    monkeypatch.setattr(baml_client, "b", model)
    return model
