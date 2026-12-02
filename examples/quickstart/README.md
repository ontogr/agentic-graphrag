# Quickstart

This example adds one note to an embedded graph in a temporary folder, applies a fixed extraction result, and prints the passages that a search finds. It needs no language model, no embedding download and no database server.

```bash
uv run python examples/quickstart/quickstart.py
```

The extraction result and the embedder are stubs in `quickstart.py`. Replace them with a client model and a real embedder to search meaningful content. The script exits with an error when the search finds no passage.
