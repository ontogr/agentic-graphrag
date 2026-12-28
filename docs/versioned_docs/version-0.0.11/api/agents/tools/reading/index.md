---
title: agrag.agents.tools.reading
sidebar_label: reading
---

# `agrag.agents.tools.reading` \{#agrag-agents-tools-reading}

Reading tools of the evidence agent: the five reader calls and theme search.

The tools answer from one `EvidenceReader`, so a run shares one view of the graph
and its short ids. A refused call returns its reason as the tool text. A failed read
of the graph raises, so the open workflow steps of the run fail.

**Functions:**

- [**make_reading_tools**](make_reading_tools.md) – Return the reading tools of one run, and the reader that answers them.
