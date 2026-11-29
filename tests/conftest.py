"""Adds test markers by directory."""

import os

import pytest


# Rerank stays off unless a test enables it, so no test downloads a
# cross-encoder model and no test depends on a developer's .env.
os.environ.setdefault("RETRIEVAL_RERANK_ENABLED", "false")

FAKE_EMBEDDING_DIMENSIONS = 4


def pytest_configure(config: pytest.Config) -> None:
    """Register the backend and store-isolation markers."""
    config.addinivalue_line(
        "markers",
        "neo4j_only: Depends on Neo4j-only behavior; skipped on other graph backends",
    )
    config.addinivalue_line(
        "markers",
        "isolate_server: Needs a service instance that no other test case uses",
    )


def pytest_collection_modifyitems(
    config: pytest.Config, items: list[pytest.Item]
) -> None:
    """Add markers to tests under tests/integration/.

    Each collected test under tests/integration/ gets the integration,
    enable_socket, and flaky markers. Test files must not add these markers
    directly. End-to-end tests run on xdist workers like other cases because
    each case gets its own store state.

    Args:
        config: The pytest run configuration.
        items: The collected test items.
    """
    backend = os.environ.get("AGRAG_TEST_BACKENDS", "neo4j").strip() or "neo4j"
    for item in items:
        if backend != "neo4j" and item.get_closest_marker("neo4j_only"):
            item.add_marker(
                pytest.mark.skip(reason=f"depends on Neo4j; backend is {backend}")
            )
        path = str(item.path).replace("\\", "/")
        if "tests/integration" in path:
            item.add_marker(pytest.mark.integration)
            item.add_marker(pytest.mark.enable_socket)
            item.add_marker(
                pytest.mark.flaky(
                    reruns=3, reruns_delay=30, rerun_except=[AssertionError]
                )
            )
        if "tests/integration/e2e" in path:
            item.add_marker(pytest.mark.slow)
