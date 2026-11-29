---
title: agrag.ingestion.reports
sidebar_label: reports
---

# `agrag.ingestion.reports` \{#agrag-ingestion-reports}

Reports returned by Graph pipeline operations.

One class per module under this package; this init re-exports them so
`from agrag.ingestion.reports import AddResult` keeps working.

**Modules:**

- [**add_result**](add_result/index.md) – Graph.add()'s result type.
- [**community_detection_report**](community_detection_report/index.md) – Graph.detect_communities()'s result type.
- [**consolidation_report**](consolidation_report/index.md) – Graph.consolidate()'s result type.
- [**conversion_report**](conversion_report/index.md) – The report returned by Graph.convert_candidates.
- [**escalation_report**](escalation_report/index.md) – The escalation summary of a Graph.add() or Graph.update() call.
- [**reevaluation_report**](reevaluation_report/index.md) – Graph.reevaluate()'s result type.
- [**update_result**](update_result/index.md) – Result returned by document lifecycle operations.

**Classes:**

- [**AddResult**](add_result/AddResult.md) – Return type of Graph.add(). One summary per pipeline stage.
- [**ApplyReport**](conversion_report/ApplyReport.md) – Report schema publication, candidate conversion, and optional export.
- [**CommunityDetectionReport**](community_detection_report/CommunityDetectionReport.md) – Report from Graph.detect_communities().
- [**ConsolidationReport**](consolidation_report/ConsolidationReport.md) – Report from Graph.consolidate().
- [**ConversionReport**](conversion_report/ConversionReport.md) – What a candidate conversion did.
- [**EscalationReport**](escalation_report/EscalationReport.md) – How many chunks the LLM extractor read, and how many it left alone.
- [**ReevaluationReport**](reevaluation_report/ReevaluationReport.md) – Report from Graph.reevaluate().
- [**UpdateResult**](update_result/UpdateResult.md) – Summary of an update or soft deletion.
