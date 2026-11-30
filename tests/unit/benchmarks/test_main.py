"""Tests the command-line argument checks of ``python -m benchmarks``."""

import argparse

import pytest

from agrag.ingestion.extract import ExtractionLLMSettings
from agrag.llm.client_config import LLMClientConfig
from benchmarks import __main__ as benchmark_cli
from benchmarks.__main__ import main


def _llm_settings(strategy: str) -> ExtractionLLMSettings:
    """Build two extraction clients under the given strategy."""
    return ExtractionLLMSettings(
        clients=[
            LLMClientConfig(name="first", provider="anthropic", model="model-a"),
            LLMClientConfig(name="second", provider="openai", model="model-b"),
        ],
        strategy=strategy,
    )


class TestMain:
    """Argument validation happens before any run starts."""

    @pytest.mark.parametrize("value", ["0", "-1"])
    def test_rejects_non_positive_concurrency(self, value, capsys):
        """Rejects a concurrency that would leave every task waiting."""
        with pytest.raises(SystemExit) as exit_info:
            main(["run", "fake", "--mode", "lite", "--concurrency", value])

        assert exit_info.value.code == 2
        assert "--concurrency" in capsys.readouterr().err

    @pytest.mark.parametrize("value", ["0", "-5"])
    def test_rejects_non_positive_chunk_size(self, value, capsys):
        """Rejects a chunk size that no text can fit."""
        with pytest.raises(SystemExit) as exit_info:
            main(["dry-run", "fake", "--mode", "lite", "--chunk-size", value])

        assert exit_info.value.code == 2
        assert "--chunk-size" in capsys.readouterr().err


class TestExtractionModel:
    """The extraction identity names every client that can answer a call."""

    @pytest.mark.parametrize(
        ("strategy", "model_ids"),
        [
            pytest.param("single", "model-a", id="single"),
            pytest.param("fallback", "model-a, model-b", id="fallback"),
            pytest.param("round_robin", "model-a, model-b", id="round_robin"),
        ],
    )
    def test_names_the_clients_the_strategy_can_reach(
        self, strategy, model_ids, monkeypatch
    ):
        """Names only clients[0] for single and all clients for the others."""
        monkeypatch.setattr(
            benchmark_cli,
            "load_extraction_llm_settings",
            lambda: _llm_settings(strategy),
        )

        _, model, _ = benchmark_cli._extraction_model(
            argparse.Namespace(extractor="llm")
        )

        assert model["model_id"] == model_ids
