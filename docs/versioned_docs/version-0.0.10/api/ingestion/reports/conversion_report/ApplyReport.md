---
title: agrag.ingestion.reports.conversion_report.ApplyReport
sidebar_label: ApplyReport
---

# `agrag.ingestion.reports.conversion_report.ApplyReport` \{#agrag-ingestion-reports-conversion_report-ApplyReport}

Bases: <code>BaseModel</code>

Report schema publication, candidate conversion, and optional export.

**Attributes:**

- [**schema_version**](#agrag-ingestion-reports-conversion_report-ApplyReport-schema_version) (<code>str</code>) – Schema version after applying the patch.
- [**schema_published**](#agrag-ingestion-reports-conversion_report-ApplyReport-schema_published) (<code>bool</code>) – Whether this call published a new schema version.
- [**conversion**](#agrag-ingestion-reports-conversion_report-ApplyReport-conversion) (<code>[ConversionReport](ConversionReport.md)</code>) – Outcome of converting the approved candidates.
- [**exported_to**](#agrag-ingestion-reports-conversion_report-ApplyReport-exported_to) (<code>str | None</code>) – Destination of the YAML export, if requested.

## `conversion` \{#agrag-ingestion-reports-conversion_report-ApplyReport-conversion}

```python
conversion: ConversionReport
```

## `exported_to` \{#agrag-ingestion-reports-conversion_report-ApplyReport-exported_to}

```python
exported_to: str | None = None
```

## `schema_published` \{#agrag-ingestion-reports-conversion_report-ApplyReport-schema_published}

```python
schema_published: bool
```

## `schema_version` \{#agrag-ingestion-reports-conversion_report-ApplyReport-schema_version}

```python
schema_version: str
```
