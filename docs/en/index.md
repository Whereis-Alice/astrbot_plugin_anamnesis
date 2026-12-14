---
layout: home
title: Anamnesis
titleTemplate: Intelligent long-term memory plugin
hero:
  name: Anamnesis
  text: Intelligent long-term memory for AstrBot
  tagline: Preserve durable preferences, relationships, agreements, and project context while keeping memory fresh through a controllable lifecycle.
  image:
    src: https://github.com/Whereis-Alice/astrbot_plugin_anamnesis/raw/master/logo.png
    alt: Anamnesis logo
  actions:
    - theme: brand
      text: Quick Start
      link: /en/guide/getting-started
    - theme: alt
      text: Architecture
      link: /en/architecture
features:
  - title: Automatic long-term memory
    details: Conversations are summarized into searchable long-term memories after the configured trigger rounds.
  - title: Agent recall and write tools
    details: Registers anamnesis_recall_memory and anamnesis_memorize_memory for agent/tool-loop scenarios.
  - title: Dual-route retrieval
    details: Document and graph routes each support keyword and vector retrieval, then merge rankings with RRF.
  - title: Time-aware lifecycle
    details: Memory atoms have TTL, decay, access reinforcement, and cleanup behavior.
  - title: Plugin Pages dashboard
    details: Filter, batch-process, and merge memories; inspect task progress and actual recall traces; and browse graph relationships in AstrBot Pages.
  - title: Data safety
    details: Version backups, pre-migration backups, index rollback, and transactional deletion reduce upgrade risk.
---

<img class="diagram" src="/images/architecture-flow.svg" alt="Anamnesis runtime architecture">

## Who is this for?

Start with [Quick Start](/en/guide/getting-started) if you want to install and use the plugin.  
Read [Features](/en/features) and [Architecture](/en/architecture) if you want to understand how the memory system stores facts, retrieves relationships, and ages older context.

::: tip Documentation scope
This site keeps the user guide, feature explanation, and architecture overview. Old phase notes, internal development docs, and outdated API drafts are intentionally left out.
:::
