---
title: agrag.decisions.decision_revision
sidebar_label: decision_revision
---

# `agrag.decisions.decision_revision` \{#agrag-decisions-decision_revision}

```python
decision_revision(lookup:DecisionLookup) -> str
```

Serialize a decision read so an approval can bind to its exact state.

Read-time support staleness is excluded because it is not stored. A
decision read with it and a decision read without it share one revision.
