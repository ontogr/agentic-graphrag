"""Start the stdio proxy or the graph owner with the deterministic test embedder.

Usage: ``python _owner_entries.py proxy`` runs a stdio proxy that starts this
file as the owner with ``python _owner_entries.py owner``. The owner uses the
bag-of-words embedder, so no model is downloaded.
"""

import sys
from pathlib import Path

import anyio

from agrag.mcp_server.owner.proxy import run_proxy
from agrag.mcp_server.owner.serve import run_owner_process
from tests.integration.retrieval.evidence._corpus import BagOfWordsEmbedder


_THIS_FILE = Path(__file__).resolve()


def main() -> None:
    """Run the requested role, and pass the test owner command to the proxy."""
    if sys.argv[1:] == ["owner"]:
        run_owner_process(BagOfWordsEmbedder())
        return
    anyio.run(run_proxy, [sys.executable, str(_THIS_FILE), "owner"])


if __name__ == "__main__":
    main()
