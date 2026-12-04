---
title: agrag.ingestion.client_work.extraction
sidebar_label: extraction
---

# `agrag.ingestion.client_work.extraction` \{#agrag-ingestion-client_work-extraction}

Chunk extraction work an MCP client performs in client mode.

**Functions:**

- [**attach_llm_work**](attach_llm_work.md) – Return copies of `chunks` carrying their recorded language work.
- [**extraction_content_version**](extraction_content_version.md) – Return the hash of the inputs that determine one extraction item.
- [**extraction_output_schema**](extraction_output_schema.md) – Build the JSON schema for one client extraction result.
- [**extraction_schema_types**](extraction_schema_types.md) – Describe the entity and relation types a client may return.
- [**stored_local_result**](stored_local_result.md) – Parse the local extraction result stored on a pending chunk.
- [**validate_extraction_reply**](validate_extraction_reply.md) – Validate one client result against the schema and its source chunk.

**Attributes:**

- [**EXTRACTION_INSTRUCTIONS**](EXTRACTION_INSTRUCTIONS.md) –
