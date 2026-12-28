---
title: agrag.ingestion.client_work.extraction
sidebar_label: extraction
---

# `agrag.ingestion.client_work.extraction` \{#agrag-ingestion-client_work-extraction}

Chunk extraction work an MCP client performs in client mode.

**Functions:**

- [**attach_llm_work**](attach_llm_work.md) – Return copies of `chunks` carrying their recorded language work.
- [**extraction_content_version**](extraction_content_version.md) – Return the hash of the inputs that determine one extraction item.
- [**stored_local_result**](stored_local_result.md) – Parse the local extraction result stored on a pending chunk.
- [**unknown_type_errors**](unknown_type_errors.md) – Return the errors of a reply that uses types the schema does not declare.
- [**validate_extraction_reply**](validate_extraction_reply.md) – Parse one client extraction result into the shared reply model.
