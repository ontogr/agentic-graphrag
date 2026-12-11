---
title: agrag.loaders.docling.loader
sidebar_label: loader
---

# `agrag.loaders.docling.loader` \{#agrag-loaders-docling-loader}

Docling-backed loaders.

`DoclingLoader` reads Markdown, MDX, HTML, AsciiDoc, DOCX, PPTX and XLSX
without a model. `DoclingPdfLoader` reads PDF and image files with the `docling`
extra. Importing this module does not import the docling library: the loaders import
it when they convert.

**Classes:**

- [**DoclingLoader**](DoclingLoader.md) – Reads Markdown, MDX, HTML, AsciiDoc, DOCX, PPTX and XLSX files with docling.
- [**DoclingPdfLoader**](DoclingPdfLoader.md) – Reads PDF and image files with docling.
