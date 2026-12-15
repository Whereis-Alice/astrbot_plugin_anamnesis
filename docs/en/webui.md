# WebUI

Version 3.9.0 adds a Diagnostics page, the complete settings workspace, eight skins, and a 3D star map. Diagnostics covers recall traces, group memories, cross-plugin read-grant status/audit, and successful MemoryProcessor LLM calls during the current plugin run. Usage does not retain prompts or replies; query text remains off in recall traces by default. Group totals include active memories, and grant audit history is bounded. The 3D graph supports search, node selection, pausing motion, relation filtering, and camera reset; switch to 2D if WebGL is unavailable.

Version 3.8.0 added the Runtime page for actual-recall traces, manual/idle summary progress, and exact-session/persona read grants for other AstrBot plugins (AstrBot 4.30.4+; disabled by default). The Memory page can preview, confirm, track, cancel, or undo a merge of 2–20 memories from one session. The source scope, persona, and actual chat origin must match.

Group filtering by name or ID, cross-page selection, and batch-deletion progress are available on the Memory page. On User profiles, search group names or IDs, use quick picks, and see each group's distinct contact count; selecting a group scopes the preview, current facts, and evidence to that source.

The Appearance panel offers Archive, Studio, Pink Cat, macOS 26 Liquid Glass, Studio · Air, Paper, Terminal, and Ink skins, plus light/dark/system modes, accent and wallpaper controls, glass effects, and density. Preferences stay in the current browser. Uploaded images are resized in the browser. Settings exposes all 205 schema fields: 20 common items and the rest in advanced categories. It supports category filters, cross-category search, non-default filtering, resets, and drafts across tabs. Reload the plugin after saving.

Since 3.5.18, a profile fact's details offer “Pause adoption”. Pause an incorrect interpretation and record a reason while retaining text, evidence and review history. Paused facts are excluded from injection and active previews until an administrator explicitly confirms resuming. Editing or automatic extraction cannot release the hold. Actions bind to the current scope, key, claim ID and revision; refresh stale details. Normal memory summaries are separate data and should be edited or archived separately when incorrect.

3.5.0 adds profile review, evidence and history, date-range debugging, and an Administration page for recovery, correction rollback, import jobs, independent evaluation and optional events. See [the update guide](/en/memorix-adaptations-3.5.0).

Anamnesis uses AstrBot official Plugin Pages for its dashboard. No extra web server is required.

## Entry

Open AstrBot WebUI:

`Plugins -> Anamnesis -> Pages -> dashboard`

AstrBot `4.24.2` or later is recommended. Older versions can still run the plugin, but the dashboard may be unavailable.

## Dashboard areas

| Area | Purpose |
| --- | --- |
| Memory management | Inspect and filter memories; edit summaries, topics, key facts, status, and importance; batch-delete; import and export |
| User profiles | Find people by name, account or latest known group; read complete categorized facts per chat source, with exact editing, deletion and source-memory navigation |
| Recall debugging | Enter a query and inspect returned memories and ranking |
| Graph view | Browse entities, relationships, and memory connections |
| System status | Review active, archived, and deleted counts plus graph, atom, importance, and session statistics |
| Prompt management | Browse prompts by category, edit overrides, identify customized templates, and restore or load defaults |
| Runtime management | Review summary jobs and actual-recall traces; manage cross-plugin read grants |
| Diagnostics | Inspect recall lineage, group memories, read-grant status/audit, and model-call usage |
| Settings | Edit common settings or the full advanced configuration; reload the plugin after saving |

## Merge selected memories

1. Select 2–20 active memories on the Memory page. They must belong to one actual source session, memory scope, and persona, with no in-flight write.
2. Click **Merge** and review the live source facts alongside the LLM-generated result. If source content or lifecycle changes after preview, create a new preview.
3. Confirm to run the job in the background. The page and progress panel show source progress. After completion, undo the batch; source memories remain as recoverable archives, and undo restores them and removes the merged result.

The confirmation token stays in the current page and expires after five minutes. Leaving or refreshing the page requires a new preview. Merge archiving is a separate operation from permanent deletion.

## Runtime and recall diagnostics

The Runtime page shows background manual and optional idle-summary jobs, window progress, and final states. The summarize command still targets the current chat. Enter a full source origin on the page to start a task for another session. Idle summaries are off by default and can be enabled in plugin settings.

Actual-recall traces include the strategy, candidate IDs and score components, IDs actually injected, status, and elapsed time. A bounded number of records stay in memory and are cleared when the plugin reloads. Query text is not stored by default. Enable `recall_engine.trace_store_query` only when query content is specifically needed for troubleshooting.

Cross-plugin reads use an optional in-process host service, not an extra HTTP listener. Run AstrBot 4.30.4+, enable `plugin_service.enabled`, and reload the plugin. Then an administrator can issue a time-limited grant for one complete source origin and explicit persona. The token is shown once and can be revoked; callers can read only recent memories or search results within that grant.

## Manage memories by group

1. Open the group picker on the Memory page and search by group name or ID. Choose the group on the relevant platform. The group filter works alongside keyword, status, and type. Older records without a group name show the group ID.
2. Select the memories you want to process. Selection stays while paging and clears when you change the filters. Confirm the selection count and deletion mode before submitting. Each batch accepts up to 2,000 memories.
3. The progress panel shows the number of items processed, removed, and failed. Moving memories to Recovery Center archives them. Undo the batch from the progress panel or restore it in Administration. Permanent deletion is a separate choice in the confirmation dialog.

To back up a group, choose JSON or CSV under Import / export. With no selection, group export includes the entire group, including archived memories and rows hidden by other filters. With a selection, export includes the checked rows. Clear the group and selection to export the whole library.

## Memory details and lifecycle

Since 3.5.17, profiles open as responsive contact cards with names, accounts, recent groups, active fact previews and last-seen time. Click a card to read, edit or review the complete profile, then return to the people list. Source filters and isolation details are collapsed by default. Grouping one identity for display preserves each fact's stored chat scope.

The User profiles page exposes all saved facts and is intended only for administrators with plugin-page access. Existing facts remain visible, editable, and deletable when extraction is off. The directory shows the latest known group, and the reader separates complete facts by category and chat source. Use View / Edit to change the title, value, category, confidence and expiry. By default, profiles are separated by platform, user identity, and `unified_msg_origin` chat origin, not by each new conversation record created by `/new`. Editing or deleting a profile fact does not delete its associated normal memory. Since 3.4.1, facts with missing or inactive source memories stop being injected; their saved profile rows remain here for administrator inspection.

Since 3.4.2, latest group labels are stored separately from each fact's original chat source. Shared user profiles also display separate source-chat sections. Events without an account ID do not create profiles, and invalid source memories do not consume the injection quota for valid facts.

- Editing a summary, topic, or key fact rebuilds that memory's embedding, BM25, graph, atom, and related derived data. Status-only or importance-only edits do not unconditionally rebuild every index.
- Memories above the source-retention threshold show source messages in the detail panel. When at least two source messages are available, the Dashboard can call the LLM to replace the memory with a new summary.
- Changing status to `archived` removes a memory from normal recall indexes while retaining its source document. Changing it back to `active` regenerates its embedding and derived indexes.

::: warning
Permanent deletion cannot be undone. Recovery Center removes memories from normal recall. Restoring them requires a working embedding provider.
:::

## Prompt management

The prompt page shows each template's purpose, variables, and default or customized state. The editor can save an override, load default content for further editing, or remove an override and restore the built-in default. Templates marked as JSON must remain valid JSON or saving is rejected.

Prompt overrides live in the plugin data directory and do not modify repository templates, so they remain in place across plugin upgrades.

## What the graph view is good for

| Observation | Example |
| --- | --- |
| High-frequency entities | Users, projects, places, group topics |
| Stable relationships | "A person likes something", "a project depends on a technology" |
| Cross-memory links | The same entity appearing across multiple conversations |
| Aging risk | Low-importance relationships that have not been accessed for a long time |

::: tip
The graph page shows a constrained subgraph of recent memories by default (node/edge caps apply). Click the **Full Graph** button to load every node and relation.
:::

::: tip
Dashboard operations reuse the plugin runtime MemoryEngine and GraphStore, so they do not bypass backend data safety logic.
:::

Background index checks and large rebuild progress are currently exposed through `/anam status`. See [Commands](/en/commands#index-maintenance-states) for states and recovery guidance.

## Memory migration

The memory page supports JSON and CSV:

- Export uses the selected rows first, then the current group, then the entire library.
- Native JSON and CSV round-trip summaries, scopes, personas, structured metadata, retained source messages, and atom lifecycles. Expired, forgotten, and superseded facts stay hidden after import.
- External JSON may use `content`, `text`, `summary`, or `memory` for summary text. Collections may use `memories`, `long_term_memories`, `short_term_memories`, or conversation maps keyed by session ID.
- Import always runs a preview first. By default it skips duplicates using summary content + session ID + persona ID; duplicates can be explicitly allowed.
- A source-only conversation without a summary makes one LLM call per imported item. Successful imports use the complete configured write pipeline: embeddings are regenerated, while graph and atom indexes are generated when those features are enabled and the imported data qualifies.

Imports restore the original status after sources and lifecycles are saved, and remove staging records on failure. Historical message IDs, revisions, and window positions are retained as import provenance and do not participate in current-chat history rollback. Archived records remain available in the dashboard and retain their original fact lifetimes when restored.

One file may contain up to 10,000 memories and must not exceed 50 MiB. Exports can contain sensitive source messages and should be protected like database backups.
