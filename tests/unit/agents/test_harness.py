"""Check optional DeepAgents imports and per-provider registration."""

import subprocess
import sys
from collections.abc import Iterator
from types import SimpleNamespace

import pytest

from agrag.agents.harness import (
    _HARNESS_PROFILE_REGISTERED,
    ensure_harness_profile,
)


@pytest.fixture(autouse=True)
def _clean_guard() -> Iterator[None]:
    """Isolate registration-guard changes made by each test."""
    previous = set(_HARNESS_PROFILE_REGISTERED)
    _HARNESS_PROFILE_REGISTERED.clear()
    yield
    _HARNESS_PROFILE_REGISTERED.clear()
    _HARNESS_PROFILE_REGISTERED.update(previous)


class TestHarness:
    """Tests DeepAgents profile registration and provider-key mapping."""

    def test_registers_one_restricted_profile_per_provider(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Repeated setup leaves each provider with one restricted profile."""
        profiles: dict[str, SimpleNamespace] = {}

        def register(provider: str, profile: SimpleNamespace) -> None:
            if provider in profiles:
                raise ValueError(f"Duplicate profile for {provider}")
            profiles[provider] = profile

        monkeypatch.setitem(
            sys.modules,
            "deepagents",
            SimpleNamespace(
                HarnessProfile=SimpleNamespace,
                GeneralPurposeSubagentProfile=SimpleNamespace,
                register_harness_profile=register,
            ),
        )
        ensure_harness_profile("openai")
        ensure_harness_profile("anthropic")
        ensure_harness_profile("openai")

        assert set(profiles) == {"openai", "anthropic"}
        for profile in profiles.values():
            assert "execute" in profile.excluded_tools
            assert profile.general_purpose_subagent.enabled is False

    def test_importable_without_deepagents_installed(self) -> None:
        """Importing the module never imports deepagents."""
        code = (
            "import sys\n"
            "sys.modules['deepagents'] = None\n"
            "import agrag.agents.harness\n"
            "print('ok')\n"
        )
        result = subprocess.run(
            [sys.executable, "-c", code],
            capture_output=True,
            text=True,
            check=False,
        )
        assert "ok" in result.stdout
        assert result.returncode == 0
