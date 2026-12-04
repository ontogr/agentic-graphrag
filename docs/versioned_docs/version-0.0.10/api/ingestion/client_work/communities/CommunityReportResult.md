---
title: agrag.ingestion.client_work.communities.CommunityReportResult
sidebar_label: CommunityReportResult
---

# `agrag.ingestion.client_work.communities.CommunityReportResult` \{#agrag-ingestion-client_work-communities-CommunityReportResult}

Bases: <code>BaseModel</code>

A client report for one pending community.

**Attributes:**

- [**findings**](#agrag-ingestion-client_work-communities-CommunityReportResult-findings) (<code>list\[str\]</code>) –
- [**model_config**](#agrag-ingestion-client_work-communities-CommunityReportResult-model_config) –
- [**rating**](#agrag-ingestion-client_work-communities-CommunityReportResult-rating) (<code>float</code>) –
- [**rating_explanation**](#agrag-ingestion-client_work-communities-CommunityReportResult-rating_explanation) (<code>str</code>) –
- [**summary**](#agrag-ingestion-client_work-communities-CommunityReportResult-summary) (<code>str</code>) –
- [**title**](#agrag-ingestion-client_work-communities-CommunityReportResult-title) (<code>str</code>) –

## `findings` \{#agrag-ingestion-client_work-communities-CommunityReportResult-findings}

```python
findings: list[str] = Field(default_factory=list)
```

## `model_config` \{#agrag-ingestion-client_work-communities-CommunityReportResult-model_config}

```python
model_config = ConfigDict(extra='forbid')
```

## `rating` \{#agrag-ingestion-client_work-communities-CommunityReportResult-rating}

```python
rating: float = Field(ge=0.0, le=10.0)
```

## `rating_explanation` \{#agrag-ingestion-client_work-communities-CommunityReportResult-rating_explanation}

```python
rating_explanation: str
```

## `summary` \{#agrag-ingestion-client_work-communities-CommunityReportResult-summary}

```python
summary: str
```

## `title` \{#agrag-ingestion-client_work-communities-CommunityReportResult-title}

```python
title: str
```
