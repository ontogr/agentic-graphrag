---
title: agrag.ingestion.extract
sidebar_label: extract
---

# `agrag.ingestion.extract` \{#agrag-ingestion-extract}

The Extractor interface: reads one Chunk and produces an ExtractionResult.

**Classes:**

- [**BAMLExtractor**](BAMLExtractor.md) – Extract entities and relations with an LLM through a typed BAML function.
- [**ExtractionLLMSettings**](ExtractionLLMSettings.md) – Env-backed LLM client configuration for the extraction role.
- [**Extractor**](Extractor.md) – Reads one chunk and returns the entities, relations and claims it contains.
- [**ExtractorMissingExtraError**](ExtractorMissingExtraError.md) – An Extractor needs a package extra that is not installed.
- [**GlinerExtractor**](GlinerExtractor.md) – Extracts entities and relations with a local GLiNER2.5 model.
- [**LLMExtractor**](LLMExtractor.md) – LLM role that may receive entities found by an earlier extractor.
- [**UnparsableExtractionError**](UnparsableExtractionError.md) – The LLM replied, but the reply holds no JSON answer.

**Functions:**

- [**convert_reply**](convert_reply.md) – Turn one typed reply into an extraction result for a single chunk.
- [**load_extraction_llm_settings**](load_extraction_llm_settings.md) – Return extraction LLM settings, or None when no endpoint is configured.
- [**render_extraction_prompt**](render_extraction_prompt.md) – Render the extraction prompt without calling a model.
- [**validate_extraction**](validate_extraction.md) – Drop entities and relations that the schema does not declare.
- [**with_extraction_id**](with_extraction_id.md) – Return the final result of one passage with one extraction id on its entities.

**Attributes:**

- [**logger**](logger.md) –
