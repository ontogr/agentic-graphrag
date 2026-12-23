---
title: agrag.ingestion.client_work.enrichment
sidebar_label: enrichment
---

# `agrag.ingestion.client_work.enrichment` \{#agrag-ingestion-client_work-enrichment}

The small seam between client work tools and the enrichment handlers.

The extraction kind and the Graph and MCP dispatch live with client
extraction work. This module owns only the two enrichment kinds, so both
halves can be combined without changing either handler.

**Functions:**

- [**apply_enrichment_item**](apply_enrichment_item.md) – Apply one client result for an enrichment kind.
- [**count_enrichment_items**](count_enrichment_items.md) – Count every pending item of one enrichment kind.
- [**enrichment_kind**](enrichment_kind.md) – Parse one kind, naming the valid kinds when the value is unknown.
- [**list_enrichment_items**](list_enrichment_items.md) – List pending items for one enrichment kind.
- [**source_document_keys**](source_document_keys.md) – Return the document keys an item derives from.
- [**validate_enrichment_output**](validate_enrichment_output.md) – Return why a client output is invalid for its item, or None when valid.

**Attributes:**

- [**ENRICHMENT_INSTRUCTIONS**](ENRICHMENT_INSTRUCTIONS.md) (<code>dict\[[EnrichmentKind](../../../common/data_models/client_enrichment/EnrichmentKind.md), str\]</code>) –
- [**ENRICHMENT_OUTPUT_SCHEMA**](ENRICHMENT_OUTPUT_SCHEMA.md) (<code>dict\[[EnrichmentKind](../../../common/data_models/client_enrichment/EnrichmentKind.md), dict\[str, object\]\]</code>) –
- [**ENRICHMENT_PAGE_CHARS**](ENRICHMENT_PAGE_CHARS.md) –
- [**GROUP_INSTRUCTIONS**](GROUP_INSTRUCTIONS.md) –
- [**GROUP_OUTPUT_SCHEMA**](GROUP_OUTPUT_SCHEMA.md) (<code>dict\[str, object\]</code>) –
- [**GROUP_RULES**](GROUP_RULES.md) –
