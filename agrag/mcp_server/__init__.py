"""Local MCP server for the evidence and history operations, served over stdio.

The server registers its tools for every client. It exposes bounded evidence
search, navigation and citation tools, project-scoped task and decision tools,
and destructive operations that ask for confirmation. ``MCP_READ_ONLY`` and
the document scope restrict what a tool may do; no setting unlocks a tool.
Destructive tools preview the change and require a confirmation token when the
client cannot answer a form-elicitation prompt. The document scope comes only
from server configuration, so a tool call cannot widen it. The default Relate
graph store needs no extra. The example below uses Neo4j, which needs the
``neo4j`` extra. Install it with ``uv sync --extra neo4j``.

A client starts the server with a configuration entry such as this one:

.. code-block:: json

    {
      "mcpServers": {
        "agrag-evidence": {
          "command": "uv",
          "args": ["run", "--extra", "neo4j", "agrag-mcp"],
          "env": {
            "NEO4J_URI": "bolt://localhost:7687",
            "NEO4J_USERNAME": "neo4j",
            "NEO4J_PASSWORD": "<password>",
            "MCP_SCOPE_DOCUMENT_KEYS": "privacy_qa/Keep.txt"
          }
        }
      }
    }

``MCP_SCOPE_DOCUMENT_KEYS`` takes a comma-separated list of document
keys. The server refuses to start when the list is empty. Logs go to stderr,
and stdout carries only protocol messages.

Semantic and hybrid search need the same ``EMBEDDING_*`` settings that ingestion
used. Each such call compares the query embedder's dimension with the vector
index. When dimensions differ, semantic search fails and hybrid search returns
lexical hits only. Equal dimensions do not verify model identity. The command
uses FastEmbed. To use another backend, pass its embedder to ``build_server``.
"""
