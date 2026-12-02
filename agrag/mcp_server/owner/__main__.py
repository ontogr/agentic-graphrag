"""Run the graph owner for the project graph named by ``AGRAG_GRAPH_DIR``."""

from agrag.embedding import EmbeddingSettings, FastEmbedEmbedder
from agrag.mcp_server.owner.serve import run_owner_process


def main() -> None:
    """Serve the graph with the default FastEmbed embedder."""
    run_owner_process(FastEmbedEmbedder(settings=EmbeddingSettings()))


if __name__ == "__main__":
    main()
