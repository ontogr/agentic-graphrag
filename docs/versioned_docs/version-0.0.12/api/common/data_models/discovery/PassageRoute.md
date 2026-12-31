---
title: agrag.common.data_models.discovery.PassageRoute
sidebar_label: PassageRoute
---

# `agrag.common.data_models.discovery.PassageRoute` \{#agrag-common-data_models-discovery-PassageRoute}

Bases: <code>BaseModel</code>

The unchanged passage search.

**Attributes:**

- [**status**](#agrag-common-data_models-discovery-PassageRoute-status) (<code>[DiscoveryStatus](DiscoveryStatus.md)</code>) – The outcome in the terms of the other routes.
- [**result**](#agrag-common-data_models-discovery-PassageRoute-result) (<code>[EvidenceSearchResult](../evidence/EvidenceSearchResult.md) | None</code>) – What passage search returned, or None when it raised.
- [**detail**](#agrag-common-data_models-discovery-PassageRoute-detail) (<code>str | None</code>) – What went wrong, or None.

## `detail` \{#agrag-common-data_models-discovery-PassageRoute-detail}

```python
detail: str | None = None
```

## `result` \{#agrag-common-data_models-discovery-PassageRoute-result}

```python
result: EvidenceSearchResult | None = None
```

## `status` \{#agrag-common-data_models-discovery-PassageRoute-status}

```python
status: DiscoveryStatus
```
