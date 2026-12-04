---
title: agrag.loaders.docling.loader.DoclingLoader
sidebar_label: DoclingLoader
---

# `agrag.loaders.docling.loader.DoclingLoader` \{#agrag-loaders-docling-loader-DoclingLoader}

Bases: <code>[ProseLoader](../../base/ProseLoader.md)</code>

Reads Markdown, HTML, AsciiDoc, DOCX, PPTX and XLSX files with docling.

The loader gives a document its sections from the structure that docling finds. It
needs no model and no extra. The content hash comes from the raw source bytes,
because the parsed output can change between docling versions and runs.

**Attributes:**

- [**extensions**](#agrag-loaders-docling-loader-DoclingLoader-extensions) – The formats this loader reads.

**Functions:**

- [**is_available**](#agrag-loaders-docling-loader-DoclingLoader-is_available) – Return whether the package that the loader's extra installs is present.
- [**load**](#agrag-loaders-docling-loader-DoclingLoader-load) – Yield one prose Document parsed by docling.

## `extensions` \{#agrag-loaders-docling-loader-DoclingLoader-extensions}

```python
extensions = frozenset(_formats)
```

## `extra` \{#agrag-loaders-docling-loader-DoclingLoader-extra}

```python
extra: str | None = None
```

## `extra_module` \{#agrag-loaders-docling-loader-DoclingLoader-extra_module}

```python
extra_module: str | None = None
```

## `family` \{#agrag-loaders-docling-loader-DoclingLoader-family}

```python
family = DocumentFamily.PROSE
```

## `is_available` \{#agrag-loaders-docling-loader-DoclingLoader-is_available}

```python
is_available() -> bool
```

Return whether the package that the loader's extra installs is present.

A loader with no extra is always available. The check looks the module up
without importing it, so an installed package that fails to import still
counts.

## `load` \{#agrag-loaders-docling-loader-DoclingLoader-load}

```python
load(source:SourceRef, stream:BinaryIO, read_options:ReadOptions, *, start_at:int = 0) -> Iterator[Document]
```

Yield one prose Document parsed by docling.

**Parameters:**

- **source** (<code>[SourceRef](../../types/SourceRef.md)</code>) – The source to read.
- **stream** (<code>BinaryIO</code>) – The open binary stream for the source.
- **read_options** (<code>[ReadOptions](../../types/ReadOptions.md)</code>) – The read options.
- **start_at** (<code>int</code>) – Ignored by prose loaders.

**Yields:**

- <code>[Document](../../../common/data_models/document/Document-ref.md)</code> – One Document. When `read_options.store_text` is on, its text is the
- <code>[Document](../../../common/data_models/document/Document-ref.md)</code> – docling Markdown export and its sections hold the content; with the flag
- <code>[Document](../../../common/data_models/document/Document-ref.md)</code> – off both are empty. Its title is the first heading, or the file name when
- <code>[Document](../../../common/data_models/document/Document-ref.md)</code> – the source has no heading.

**Raises:**

- <code>[DocumentTooLargeError](../../errors/DocumentTooLargeError.md)</code> – The source is larger than the configured byte
  limit.
- <code>[MissingExtraError](../../errors/MissingExtraError.md)</code> – `DoclingPdfLoader` only. A package that docling
  needs is not installed, and the error names the `docling` extra.
  It is an `UnsupportedFormatError`, so SKIP and QUARANTINE treat
  it like an unsupported format.
- <code>ImportError</code> – `DoclingLoader` only. A package that docling needs is
  not installed. This is an install problem, not a problem with the
  source, so the walker policies do not catch it.
- <code>[DocumentConversionError](../../errors/DocumentConversionError.md)</code> – Docling or its export failed on the source,
  for any other reason. Walker policies such as SKIP and QUARANTINE
  catch this error.
- <code>ValueError</code> – `read_options.max_document_bytes` is not a positive integer.

## `mime_types` \{#agrag-loaders-docling-loader-DoclingLoader-mime_types}

```python
mime_types: frozenset[str] = frozenset()
```
