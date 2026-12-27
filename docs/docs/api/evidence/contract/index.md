---
title: agrag.evidence.contract
sidebar_label: contract
---

# `agrag.evidence.contract` \{#agrag-evidence-contract}

Shared tool contract for the evidence reader, MCP tools and agent tools.

The module holds only constants, annotated argument types, and tool names and
description strings. Every surface that exposes an evidence tool imports its
names, argument bounds and descriptions from here, so the surfaces stay identical.

**Functions:**

- [**validation_message**](validation_message.md) – Return one repair line per argument error for a failed tool input.

**Attributes:**

- [**ConnectionKind**](ConnectionKind.md) –
- [**CursorArg**](CursorArg.md) –
- [**DEFAULT_MAX_EDGES**](DEFAULT_MAX_EDGES.md) –
- [**DEFAULT_MAX_NODES**](DEFAULT_MAX_NODES.md) –
- [**DEFAULT_NAV_LIMIT**](DEFAULT_NAV_LIMIT.md) –
- [**DEFAULT_NAV_MAX_CHARS**](DEFAULT_NAV_MAX_CHARS.md) –
- [**DEFAULT_REPLY_BYTES**](DEFAULT_REPLY_BYTES.md) –
- [**DEFAULT_REQUEST_DEADLINE_SECONDS**](DEFAULT_REQUEST_DEADLINE_SECONDS.md) –
- [**DEFAULT_SEARCH_LIMIT**](DEFAULT_SEARCH_LIMIT.md) –
- [**DEFAULT_SUPPORT_LIMIT**](DEFAULT_SUPPORT_LIMIT.md) –
- [**DEFAULT_THEME_LIMIT**](DEFAULT_THEME_LIMIT.md) –
- [**FIND_PATH_DESCRIPTION**](FIND_PATH_DESCRIPTION.md) –
- [**FIND_PATH_TOOL**](FIND_PATH_TOOL.md) –
- [**GET_STARTED_DESCRIPTION**](GET_STARTED_DESCRIPTION.md) –
- [**GET_STARTED_TOOL**](GET_STARTED_TOOL.md) –
- [**LIST_NEIGHBORS_DESCRIPTION**](LIST_NEIGHBORS_DESCRIPTION.md) –
- [**LIST_NEIGHBORS_TOOL**](LIST_NEIGHBORS_TOOL.md) –
- [**MAX_DEPTH**](MAX_DEPTH.md) –
- [**MAX_EXPLORE_BOUND**](MAX_EXPLORE_BOUND.md) –
- [**MAX_NAV_MAX_CHARS**](MAX_NAV_MAX_CHARS.md) –
- [**MAX_OTHER_NAMES**](MAX_OTHER_NAMES.md) –
- [**MAX_QUERY_CHARS**](MAX_QUERY_CHARS.md) –
- [**MAX_SEARCH_LIMIT**](MAX_SEARCH_LIMIT.md) –
- [**MAX_SUPPORT_LIMIT**](MAX_SUPPORT_LIMIT.md) –
- [**MAX_THEME_LIMIT**](MAX_THEME_LIMIT.md) –
- [**NeighborIdsArg**](NeighborIdsArg.md) –
- [**NeighborKindArg**](NeighborKindArg.md) –
- [**NeighborRelationArg**](NeighborRelationArg.md) –
- [**OPEN_DESCRIPTION**](OPEN_DESCRIPTION.md) –
- [**OPEN_TOOL**](OPEN_TOOL.md) –
- [**OpenIdsArg**](OpenIdsArg.md) –
- [**OpenScopeArg**](OpenScopeArg.md) –
- [**PathEndArg**](PathEndArg.md) –
- [**PathStartArg**](PathStartArg.md) –
- [**Query**](Query.md) –
- [**SEARCH_DESCRIPTION**](SEARCH_DESCRIPTION.md) –
- [**SEARCH_THEMES**](SEARCH_THEMES.md) –
- [**SEARCH_TOOL**](SEARCH_TOOL.md) –
- [**SearchQueryArg**](SearchQueryArg.md) –
- [**SearchTarget**](SearchTarget.md) –
- [**SearchTargetArg**](SearchTargetArg.md) –
- [**SourceWindow**](SourceWindow.md) –
- [**SupportLimit**](SupportLimit.md) –
- [**ThemeLimit**](ThemeLimit.md) –
- [**WithinArg**](WithinArg.md) –
