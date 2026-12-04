"""Run the graph owner for the project graph named by ``RELATE_GRAPH_DIR``."""

from functools import partial

from agrag.embedding import EmbeddingSettings, FastEmbedEmbedder
from agrag.embedding.readiness import prepare_embedding_model
from agrag.mcp_server.owner.serve import run_owner_process


def main() -> None:
    """Serve the graph with the default FastEmbed embedder."""
    settings = EmbeddingSettings()
    run_owner_process(
        FastEmbedEmbedder(settings=settings),
        prepare_model=partial(prepare_embedding_model, settings),
    )


if __name__ == "__main__":
    main()
