---
title: agrag.common.project_settings
sidebar_label: project_settings
---

# `agrag.common.project_settings` \{#agrag-common-project_settings}

Project settings from the graph folder's `config.toml`.

The file pins the settings that decide how a project's graph is built and
searched, so every session that opens the graph uses the same values.

Precedence for each setting the file defines:

1. A value set explicitly on the settings object the caller passes.
1. The file.
1. The class default.

An environment variable or `.env` value for the same setting is a session
value. When it differs from the file, the resolution raises
`ProjectSettingsConflictError` instead of choosing one silently.

**Classes:**

- [**ProjectSettings**](ProjectSettings.md) – Values read from a project settings file. A missing key keeps its default.
- [**ProjectSettingsConflictError**](ProjectSettingsConflictError.md) – A session value disagrees with the project settings file.

**Functions:**

- [**load_project_settings**](load_project_settings.md) – Read `config.toml` from a graph folder.
- [**resolve_embedding_settings**](resolve_embedding_settings.md) – Combine explicit embedder settings, the project file and the session.
- [**resolve_extraction_settings**](resolve_extraction_settings.md) – Combine explicit settings, the project file and the session.
- [**resolve_retrieval_settings**](resolve_retrieval_settings.md) – Combine explicit retrieval settings, the project file and the session.

**Attributes:**

- [**PROJECT_SETTINGS_FILE**](PROJECT_SETTINGS_FILE.md) –
