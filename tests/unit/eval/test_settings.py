"""Tests for EvalJudgeSettings.

Covers the ``EVAL_JUDGE_*`` variables, their fallback to ``LLM_*``, the missing
model id error, and the empty-temperature switch. The working directory is
empty, so the repository ``.env`` cannot satisfy a fallback.
"""

from pathlib import Path

import pytest

from agrag.eval.settings import EvalJudgeSettings


_VARIABLES = (
    "EVAL_JUDGE_BASE_URL",
    "EVAL_JUDGE_API_KEY",
    "EVAL_JUDGE_MODEL_NAME",
    "EVAL_JUDGE_TEMPERATURE",
    "LLM_BASE_URL",
    "LLM_API_KEY",
    "LLM_MODEL_NAME",
)


@pytest.fixture(autouse=True)
def clean_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Remove every judge and LLM variable and hide the repository .env."""
    for name in _VARIABLES:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.chdir(tmp_path)


class TestEvalJudgeSettings:
    """EvalJudgeSettings resolves the judge client from the environment."""

    @staticmethod
    def test_reads_dotenv_from_the_working_directory(tmp_path: Path) -> None:
        """The judge reads shared model settings from the working directory."""
        (tmp_path / ".env").write_text("LLM_MODEL_NAME=dotenv-judge\n")

        settings = EvalJudgeSettings.from_openai_compatible_env()

        assert settings.client.model == "dotenv-judge"

    @staticmethod
    def test_settings_repr_hides_judge_api_key(
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Printing judge settings does not expose the environment key."""
        secret = "x" * 5
        monkeypatch.setenv("EVAL_JUDGE_API_KEY", secret)
        monkeypatch.setenv("EVAL_JUDGE_MODEL_NAME", "judge-model")

        settings = EvalJudgeSettings.from_openai_compatible_env()

        assert secret not in repr(settings)
        assert secret not in str(settings)

    def test_uses_eval_judge_variables(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """EVAL_JUDGE_* wins over LLM_*."""
        monkeypatch.setenv("EVAL_JUDGE_BASE_URL", "http://judge/v1")
        monkeypatch.setenv("EVAL_JUDGE_API_KEY", "judge-key")
        monkeypatch.setenv("EVAL_JUDGE_MODEL_NAME", "judge-model")
        monkeypatch.setenv("LLM_MODEL_NAME", "agent-model")

        client = EvalJudgeSettings.from_openai_compatible_env().client

        assert client.model == "judge-model"
        assert client.base_url == "http://judge/v1"
        assert client.api_key is not None
        assert client.api_key.get_secret_value() == "judge-key"
        assert client.provider == "openai-generic"

    def test_falls_back_to_llm_variables(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """LLM_* configures the judge when EVAL_JUDGE_* is unset."""
        monkeypatch.setenv("LLM_BASE_URL", "http://agent/v1")
        monkeypatch.setenv("LLM_API_KEY", "agent-key")
        monkeypatch.setenv("LLM_MODEL_NAME", "agent-model")

        client = EvalJudgeSettings.from_openai_compatible_env().client

        assert client.model == "agent-model"
        assert client.base_url == "http://agent/v1"
        assert client.api_key is not None
        assert client.api_key.get_secret_value() == "agent-key"

    def test_falls_back_when_eval_judge_variables_are_empty(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """An empty EVAL_JUDGE_* value falls back to LLM_*, like an unset one."""
        monkeypatch.setenv("EVAL_JUDGE_MODEL_NAME", "")
        monkeypatch.setenv("EVAL_JUDGE_API_KEY", "")
        monkeypatch.setenv("LLM_MODEL_NAME", "agent-model")
        monkeypatch.setenv("LLM_API_KEY", "shared-key")

        client = EvalJudgeSettings.from_openai_compatible_env().client

        assert client.model == "agent-model"
        assert client.api_key is not None
        assert client.api_key.get_secret_value() == "shared-key"

    def test_raises_without_a_model_name(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """No model name, or an empty one, is an error, never a default."""
        monkeypatch.setenv("LLM_MODEL_NAME", "")

        with pytest.raises(ValueError, match="model name"):
            EvalJudgeSettings.from_openai_compatible_env()

    @pytest.mark.parametrize(("raw", "expected"), [("", None), ("0.3", 0.3)])
    def test_reads_temperature_from_env(
        self, monkeypatch: pytest.MonkeyPatch, raw: str, expected: float | None
    ) -> None:
        """An empty EVAL_JUDGE_TEMPERATURE means no temperature."""
        monkeypatch.setenv("LLM_MODEL_NAME", "m")
        monkeypatch.setenv("EVAL_JUDGE_TEMPERATURE", raw)

        assert EvalJudgeSettings.from_openai_compatible_env().temperature == expected
