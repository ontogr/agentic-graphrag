"""Check ingestion settings through environment and dotenv configuration."""

import os
from pathlib import Path

import pytest
from pydantic import ValidationError

from agrag.ingestion.settings import (
    CutoverJobSettings,
    ExtractionSettings,
    effective_mode,
)


class TestCutoverJobSettings:
    """Cutover job configuration validation."""

    def test_rejects_non_positive_lease_ttl(self) -> None:
        """A lease must stay live for a positive duration."""
        with pytest.raises(ValueError, match="greater than 0"):
            CutoverJobSettings(lease_ttl_seconds=0)


@pytest.fixture
def clean_extraction_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """Use an isolated working directory with no extraction variables."""
    monkeypatch.chdir(tmp_path)
    for name in list(os.environ):
        if name.startswith("EXTRACTION_"):
            monkeypatch.delenv(name)
    return tmp_path


@pytest.mark.usefixtures("clean_extraction_env")
class TestExtractionSettings:
    """Extraction settings read valid environment and dotenv configuration."""

    def test_reads_scalar_overrides_from_environment(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Environment values override scalar settings with typed values."""
        monkeypatch.setenv("EXTRACTION_MODEL_NAME", "fastino/gliner2.5-small-v1")
        monkeypatch.setenv("EXTRACTION_DTYPE", "bf16")
        monkeypatch.setenv("EXTRACTION_ENTITY_THRESHOLD", "0.6")
        monkeypatch.setenv("EXTRACTION_MIN_ESCALATION_WORDS", "12")
        monkeypatch.setenv("EXTRACTION_MODE", "gliner")

        settings = ExtractionSettings()

        assert settings.model_name == "fastino/gliner2.5-small-v1"
        assert settings.dtype == "bf16"
        assert settings.entity_threshold == 0.6
        assert settings.min_escalation_words == 12
        assert settings.mode == "gliner"

    def test_reads_overrides_from_dotenv(self, tmp_path: Path) -> None:
        """A working-directory .env file supplies extraction configuration."""
        (tmp_path / ".env").write_text(
            "EXTRACTION_ENTITY_THRESHOLD=0.7\n"
            'EXTRACTION_LABEL_THRESHOLDS={"Person": 0.8}\n'
        )

        settings = ExtractionSettings()

        assert settings.entity_threshold == 0.7
        assert settings.label_thresholds == {"Person": 0.8}

    @pytest.mark.parametrize(
        ("raw", "expected"),
        [("0.35", 0.35), ("0", 0.0), ("1", 1.0), ("all", "all")],
    )
    def test_parses_escalation_budget_from_environment(
        self, monkeypatch: pytest.MonkeyPatch, raw: str, expected: float | str
    ) -> None:
        """Budget accepts a fraction or the word all from the environment."""
        monkeypatch.setenv("EXTRACTION_ESCALATION_BUDGET", raw)

        assert ExtractionSettings().escalation_budget == expected

    @pytest.mark.parametrize(
        "overrides",
        [
            {"entity_threshold": 1.5},
            {"relation_threshold": -0.1},
            {"escalation_threshold": 2.0},
            {"escalation_budget": 1.5},
            {"escalation_budget": -0.1},
            {"escalation_budget": "most"},
            {"min_escalation_words": -1},
            {"label_thresholds": {"Person": 1.5}},
            {"label_thresholds": {"Person": -0.1}},
            {"dtype": "int8"},
            {"mode": "local"},
            {"mode": "GLiNER"},
            {"mode": ""},
            {"mode": "llm_only"},
            {"mode": "all"},
        ],
    )
    def test_rejects_invalid_values(self, overrides: dict[str, object]) -> None:
        """Out-of-range numbers and unknown choices are rejected."""
        with pytest.raises(ValidationError):
            ExtractionSettings(**overrides)

    def test_rejects_relation_floor_above_threshold(self) -> None:
        """The minimum returned relation score cannot exceed the keep threshold."""
        with pytest.raises(ValidationError, match="relation_floor"):
            ExtractionSettings(relation_floor=0.8, relation_threshold=0.7)

    def test_rejects_band_floor_above_entity_threshold(self) -> None:
        """The lower entity band cannot exceed the keep threshold."""
        with pytest.raises(ValidationError, match="band_floor"):
            ExtractionSettings(band_floor=0.6, entity_threshold=0.5)

    def test_ignores_extraction_llm_variables_in_dotenv(self, tmp_path: Path) -> None:
        """LLM-prefixed .env entries are ignored while extraction entries load."""
        (tmp_path / ".env").write_text(
            "EXTRACTION_LLM_STRATEGY=fallback\nEXTRACTION_ENTITY_THRESHOLD=0.7\n"
        )

        settings = ExtractionSettings()

        assert settings.entity_threshold == 0.7
        assert set(settings.model_dump()) == set(ExtractionSettings.model_fields)


class TestEffectiveMode:
    """Client extraction applies only to language model modes."""

    @pytest.mark.parametrize(
        ("mode", "client_work", "expected"),
        [
            ("gliner", False, "gliner"),
            ("gliner", True, "gliner"),
            ("hybrid", True, "client"),
            ("hybrid", False, "hybrid"),
            ("llm", True, "client"),
            ("llm", False, "llm"),
        ],
    )
    def test_selects_client_extraction_for_language_model_modes(
        self, mode: str, client_work: bool, expected: str
    ) -> None:
        """The selected mode determines whether client extraction runs."""
        assert (
            effective_mode(ExtractionSettings(mode=mode, client_work=client_work))
            == expected
        )
