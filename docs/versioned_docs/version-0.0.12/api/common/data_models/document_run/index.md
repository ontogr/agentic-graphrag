---
title: agrag.common.data_models.document_run
sidebar_label: document_run
---

# `agrag.common.data_models.document_run` \{#agrag-common-data_models-document_run}

Names, states and status of the run that saves one document chunk by chunk.

**Classes:**

- [**DocumentRunState**](DocumentRunState.md) – Lifecycle state of the run that saves one document.
- [**DocumentRunStatus**](DocumentRunStatus.md) – Progress of the run that saves one document, and the next call that moves it on.

**Functions:**

- [**build_run_status**](build_run_status.md) – Build the public status of a run from its state and unit counts.

**Attributes:**

- [**DOCUMENT_RUN_LABEL**](DOCUMENT_RUN_LABEL.md) –
- [**DOCUMENT_RUN_UNIT_LABEL**](DOCUMENT_RUN_UNIT_LABEL.md) –
- [**MAX_UNIT_ATTEMPTS**](MAX_UNIT_ATTEMPTS.md) –
