---
title: agrag.common.data_models.evidence.VersionStatus
sidebar_label: VersionStatus
---

# `agrag.common.data_models.evidence.VersionStatus` \{#agrag-common-data_models-evidence-VersionStatus}

Bases: <code>StrEnum</code>

Whether the fetched text is from the latest ingest of its document.

**Attributes:**

- [**LATEST_INGEST**](#agrag-common-data_models-evidence-VersionStatus-LATEST_INGEST) – The passage belongs to the document's latest ingest.
- [**EARLIER_INGEST**](#agrag-common-data_models-evidence-VersionStatus-EARLIER_INGEST) – The same document has been re-ingested since this text
  was written. The earlier text can still be fetched by id.

## `EARLIER_INGEST` \{#agrag-common-data_models-evidence-VersionStatus-EARLIER_INGEST}

```python
EARLIER_INGEST = 'earlier_ingest'
```

## `LATEST_INGEST` \{#agrag-common-data_models-evidence-VersionStatus-LATEST_INGEST}

```python
LATEST_INGEST = 'latest_ingest'
```
