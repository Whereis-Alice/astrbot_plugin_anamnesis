# LivingMemory 2.18.0 adaptation review

This review is pinned to LivingMemory `2.18.0`, commit [`71e37a9e16db9f29077a511495687ad87a33e25d`](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/commit/71e37a9e16db9f29077a511495687ad87a33e25d), published on 2026-12-14. Anamnesis group filtering, background batch deletion, and deletion progress are already present in this project's 3.7.0 baseline and are not counted as newly adopted upstream features here.

Version 3.8.0 reviewed and adapted these areas to this plugin's architecture:

| Upstream area | Anamnesis implementation |
| --- | --- |
| Image-description recall | Reuses a caption already present in the current AstrBot request only when the message contains an image. Supports image-only messages and makes no extra vision-model call. |
| Short follow-ups | Off by default. When enabled, reuses a small number of memories actually injected in the prior turn only after rechecking validity and matching source origin, sender, conversation branch, scope, and persona. |
| Manual and idle summary progress | Manual jobs report progress by window and `/anam summarize N` re-summarizes the latest N messages. Idle jobs are off by default, require a recorded complete assistant-reply boundary, and obey idle, message-count, cooldown, and daily-budget limits. |
| Actual-recall diagnostics | Records candidate scores, injected IDs, strategy, and outcome. A bounded trace buffer stays in memory; query text is omitted by default. |
| Embedding prefixes | Query and document prefixes are configured separately. Query prefixes do not invalidate stored document vectors; document prefixes participate in the index-generation fingerprint and trigger vector rebuilding. |
| FAISS and graph-edge lifecycle | Windows FAISS search uses a bounded two-worker pool with OpenMP limited to one thread per worker; cancellation and shutdown wait for native searches. Deleting a shared graph-edge owner rehomes surviving references in the same transaction, including stale owners left by older versions. |
| Cross-plugin read service | Provides the host in-process `memory-recall` service on AstrBot 4.30.4+, limited to revocable grants issued by an administrator for an exact origin and persona. Disabled by default; no writes or raw-message reads are exposed. |
| Settings and appearance | Common-settings filtering, advanced-settings search, an independently persisted Studio skin, and `session_policy.overrides` limited to exact origins and an allowlist of settings. Wildcards are rejected. |

Selected-memory merging, the summary-progress page, and grant management are implemented using Anamnesis administration logs, conversation boundaries, and Dashboard structure. The read service uses AstrBot's service contract instead of copying upstream internal APIs. Group filtering, cross-page selection, and background deletion are existing Anamnesis 3.7.0 capabilities.

## Adaptation boundaries

- Follow-ups, overrides, and merges remain subject to Anamnesis scope, persona, origin, live-fact lifecycle, and recovery-log checks. A selected merge requires the same actual source session, scope, and persona, and revalidates its preview snapshot before execution.
- Image recall reuses data supplied in the current AstrBot request. No caption is promised when an adapter does not provide or identify one, and no vision call is added.
- Traces are not persisted and omit query text by default. If an administrator explicitly enables query-text tracing, it remains in the bounded in-memory trace buffer only.
- The cross-plugin service is registered only when the host provides its service registration API. Older AstrBot versions can continue using the main plugin features without this optional service.

The Chinese and English READMEs, configuration references, and WebUI guides are updated with the release. The metadata, Python backup manager, `package.json`, and lockfile all use version 3.8.0. This note describes only the LivingMemory 2.18.0 features actually adapted here.
