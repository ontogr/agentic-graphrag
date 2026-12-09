---
title: agrag.ingestion.reports.add_result.report_for
sidebar_label: report_for
---

# `agrag.ingestion.reports.add_result.report_for` \{#agrag-ingestion-reports-add_result-report_for}

```python
report_for(results:Sequence[AddResult]) -> ExtractionReport
```

Summarize saved and dropped extraction counts across results.

**Parameters:**

- **results** (<code>Sequence\[[AddResult](AddResult.md)\]</code>) – The add results to summarize.

**Returns:**

- <code>[ExtractionReport](../../../common/data_models/dropped/ExtractionReport.md)</code> – The combined extraction report.
