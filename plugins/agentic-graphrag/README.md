# Agentic GraphRAG plugin

A plugin for Claude Code and Codex. It starts the Agentic GraphRAG MCP server and adds the skills that describe how to use it. With the server, your agent adds documents to a local graph, searches them with citations and records decisions. No database server is needed.

The server runs through `uvx`, so install [uv](https://docs.astral.sh/uv/) first.

## Install

In Claude Code:

```
/plugin marketplace add ontogr/agentic-graphrag
/plugin install agentic-graphrag@agentic-graphrag
```

Codex reads the same marketplace from `.agents/plugins/marketplace.json`.

## Documentation

See [Run the MCP server](https://ontogr.github.io/agentic-graphrag/stable/guides/run-the-mcp-server).
