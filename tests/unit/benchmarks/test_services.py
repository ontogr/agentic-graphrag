"""Tests the compose commands the harness issues and the service table.

A fake command runner records the commands, so no test starts Docker.
"""

import pytest
import yaml

from benchmarks.harness import services
from benchmarks.harness.services import (
    COMPOSE_FILE,
    Services,
    neo4j_settings,
)


def _services() -> tuple[Services, list[list[str]]]:
    calls: list[list[str]] = []
    return Services(runner=lambda command: calls.append(list(command))), calls


class TestServices:
    """Compose commands issued through a fake command runner."""

    def test_up_waits_for_the_service_to_be_healthy(self):
        """Up uses the benchmark compose file and waits for a healthy service."""
        manager, calls = _services()

        manager.up("fake")

        (command,) = calls
        assert command[:2] == ["docker", "compose"]
        assert command[command.index("-f") + 1] == str(COMPOSE_FILE)
        assert {"up", "--wait", "fake"} <= set(command)

    def test_stop_keeps_the_volume_and_remove_deletes_it(self):
        """Stop keeps the volume, and remove deletes that of one service only."""
        manager, calls = _services()

        manager.stop("fake")
        manager.remove("fake")

        stop, remove = calls
        assert {"stop", "fake"} <= set(stop)
        assert not {"down", "-v", "--volumes"} & set(stop)
        assert {"down", "-v", "fake"} <= set(remove)

    def test_connection_settings_use_the_loopback_address_and_the_service_port(
        self, monkeypatch
    ):
        """Connection settings use the loopback address and the service port."""
        monkeypatch.setenv(services.PASSWORD_VARIABLE, "from-the-environment")

        settings = neo4j_settings("fake")

        assert settings.uri == f"bolt://127.0.0.1:{services.SERVICE_PORTS['fake']}"
        assert settings.password.get_secret_value() == "from-the-environment"

    def test_compose_publishes_every_service_on_its_assigned_port(self):
        """The compose file and the service table name the same ports."""
        compose = yaml.safe_load(COMPOSE_FILE.read_text())

        published = {
            name: int(service["ports"][0].split(":")[1])
            for name, service in compose["services"].items()
        }

        # The package conftest adds "fake2", which has no compose service.
        assigned = {
            name: port
            for name, port in services.SERVICE_PORTS.items()
            if name != "fake2"
        }
        assert published == assigned
        assert neo4j_settings("history-conv17").uri == "bolt://127.0.0.1:7711"

    def test_connection_settings_require_the_password_variable(self, monkeypatch):
        """Connection settings require the password variable."""
        monkeypatch.delenv(services.PASSWORD_VARIABLE, raising=False)

        with pytest.raises(RuntimeError, match=services.PASSWORD_VARIABLE):
            neo4j_settings("fake")
