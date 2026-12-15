# 3.9.0 upstream adaptation

This release reviews LivingMemory 2.18.0 and adapts selected ideas to Anamnesis's data formats, Dashboard, access boundaries, and recoverable workflows. It preserves the plugin identity and database, the Archive and Studio skins, and Anamnesis features such as group memory filtering, bulk-delete progress, profile review, recovery, summary jobs, and exact read grants.

## Adapted capabilities

- The appearance panel brings the upstream theme experience into the existing Dashboard. Archive and Studio remain, joined by Pink, macOS, Light Studio, Paper, Terminal, and Ink. Browser-local controls cover color mode, accent, wallpaper, and layout without changing memories or server configuration.
- A locally bundled 3D star map extends the existing graph view. It shares filtered data and the existing inspector with 2D; worker and WebGL resources are released when the page closes, and 2D remains available when WebGL is unsupported.
- The complete plugin schema is editable in the WebUI: 20 common settings and all advanced fields use AstrBot validation and persistence, with category browsing, search, non-default filtering, resets, and save validation. Changes take effect after a plugin reload.
- User profiles support group-name/ID search, quick group selection, and distinct contact counts. Previews, current facts, and evidence follow the selected group's provenance instead of attaching current facts from private chats or other groups.
- Diagnostics shows recall lineage, active group memories, status and bounded audit records for the existing read-only service, and current-run successful MemoryProcessor LLM call/provider/token aggregates.
- Optional fallback LLM providers and a per-call timeout are available. Both are off by default. Enabling fallbacks explicitly forwards the same prompt and conversation content after a primary-model failure.

## Existing Anamnesis behavior retained

- Memory filtering and group-source statistics reuse the current group parser, scopes, and access checks. Bulk deletion continues through the existing background jobs and progress API.
- The diagnostics grant view checks and audits the existing exact-session/persona read service. It does not start a public HTTP service or grant other plugins unapproved access.
- Usage keeps only successful memory-processor call counts and aggregate token counts. If a Provider omits token usage, input and output characters provide an estimate. Prompts, conversation text, replies, and Provider objects are not retained; counters reset on plugin reload.
- Recall traces remain bounded in memory, with query content off by default.
- Theme assets and 3D dependencies ship with the plugin and include license notices; the Dashboard does not load them from a CDN.

## Data and upgrade behavior

This release does not change the database schema, rewrite existing memories or profiles, or change established access scopes across private chats, groups, and personas. Reload the plugin and reopen the Dashboard after upgrading. Existing configuration remains in place. Appearance preferences stay in the current browser and reset if that browser's site data is cleared.
