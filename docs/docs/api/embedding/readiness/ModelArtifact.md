---
title: agrag.embedding.readiness.ModelArtifact
sidebar_label: ModelArtifact
---

# `agrag.embedding.readiness.ModelArtifact` \{#agrag-embedding-readiness-ModelArtifact}

```python
ModelArtifact(name:str, repo_id:str, revision:str, file_sizes:Mapping[str, int], file_sha256:Mapping[str, str] = dict()) -> None
```

A pinned set of model files published under one revision.

**Attributes:**

- [**name**](#agrag-embedding-readiness-ModelArtifact-name) (<code>str</code>) – The cache folder key. Artifacts with different files or encodings
  need different names, so they never share a snapshot.
- [**repo_id**](#agrag-embedding-readiness-ModelArtifact-repo_id) (<code>str</code>) – The Hugging Face repository the files come from.
- [**revision**](#agrag-embedding-readiness-ModelArtifact-revision) (<code>str</code>) – The commit of `repo_id` the files are pinned to.
- [**file_sizes**](#agrag-embedding-readiness-ModelArtifact-file_sizes) (<code>Mapping\[str, int\]</code>) – Expected size in bytes of each required file, keyed by its
  path inside the snapshot. JSON files must also parse.
- [**file_sha256**](#agrag-embedding-readiness-ModelArtifact-file_sha256) (<code>Mapping\[str, str\]</code>) – Expected SHA-256 digests for some files. A download checks
  them before it is published. A warm start checks sizes and JSON only.

## `file_sha256` \{#agrag-embedding-readiness-ModelArtifact-file_sha256}

```python
file_sha256: Mapping[str, str] = field(default_factory=dict)
```

## `file_sizes` \{#agrag-embedding-readiness-ModelArtifact-file_sizes}

```python
file_sizes: Mapping[str, int]
```

## `name` \{#agrag-embedding-readiness-ModelArtifact-name}

```python
name: str
```

## `repo_id` \{#agrag-embedding-readiness-ModelArtifact-repo_id}

```python
repo_id: str
```

## `revision` \{#agrag-embedding-readiness-ModelArtifact-revision}

```python
revision: str
```
