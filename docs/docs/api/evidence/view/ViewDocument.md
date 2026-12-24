---
title: agrag.evidence.view.ViewDocument
sidebar_label: ViewDocument
---

# `agrag.evidence.view.ViewDocument` \{#agrag-evidence-view-ViewDocument}

```python
ViewDocument(node_id:str, key:str, title:str, uri:str | None, published_at:str | None, metadata:dict[str, str], content_hash:str) -> None
```

The current version of one document in the view.

**Attributes:**

- [**node_id**](#agrag-evidence-view-ViewDocument-node_id) (<code>str</code>) – The id of the document node.
- [**key**](#agrag-evidence-view-ViewDocument-key) (<code>str</code>) – The key of the document.
- [**title**](#agrag-evidence-view-ViewDocument-title) (<code>str</code>) – The stored title, or the key when there is none.
- [**uri**](#agrag-evidence-view-ViewDocument-uri) (<code>str | None</code>) – The stored address of the source.
- [**published_at**](#agrag-evidence-view-ViewDocument-published_at) (<code>str | None</code>) – The stored publication date.
- [**metadata**](#agrag-evidence-view-ViewDocument-metadata) (<code>dict\[str, str\]</code>) – The stored metadata of the source.
- [**content_hash**](#agrag-evidence-view-ViewDocument-content_hash) (<code>str</code>) – The content hash of the current version.

## `content_hash` \{#agrag-evidence-view-ViewDocument-content_hash}

```python
content_hash: str
```

## `key` \{#agrag-evidence-view-ViewDocument-key}

```python
key: str
```

## `metadata` \{#agrag-evidence-view-ViewDocument-metadata}

```python
metadata: dict[str, str]
```

## `node_id` \{#agrag-evidence-view-ViewDocument-node_id}

```python
node_id: str
```

## `published_at` \{#agrag-evidence-view-ViewDocument-published_at}

```python
published_at: str | None
```

## `title` \{#agrag-evidence-view-ViewDocument-title}

```python
title: str
```

## `uri` \{#agrag-evidence-view-ViewDocument-uri}

```python
uri: str | None
```
