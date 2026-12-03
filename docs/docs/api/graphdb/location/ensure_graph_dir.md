---
title: agrag.graphdb.location.ensure_graph_dir
sidebar_label: ensure_graph_dir
---

# `agrag.graphdb.location.ensure_graph_dir` \{#agrag-graphdb-location-ensure_graph_dir}

```python
ensure_graph_dir(graph_dir:Path | None = None) -> Path
```

Choose and create the graph directory for the current project.

An explicit `RELATE_GRAPH_DIR` takes precedence over project discovery.
Otherwise, an existing ancestor graph is preferred to the Git root.

**Parameters:**

- **graph_dir** (<code>Path | None</code>) – Explicit directory, overriding the environment.

**Raises:**

- <code>ValueError</code> – The current directory is the home or a plugin directory.
