# Laertes — Documentation Index and Status Board

**Laertes** is the *Linked Art Editor with Real Time Entity Synchronization* (and, in the *Odyssey*, the father of Odysseus). Internal identifiers keep the `lae` prefix: the Python package `lae`, the `lae` CLI, and `LAE_` settings.

**Start here.** This file tells an implementing agent what exists, what has been decided, what has been done, and where to begin. Keep the Status section current: every time a guide step is completed, tick it here in the same PR.

## 1. Current status

| Item | State |
| :-- | :-- |
| Repository | Monorepo skeleton, CI (backend, frontend, e2e, config), native PostgreSQL/QLever setup, golden corpus (244 records), core schema, profile schemas, app factory, identifiers, and label transclusion are on `main`. |
| Design | Complete and locked. See `spec/` and `decisions/REGISTER.md`. |
| Implementation plan | Complete. Five phases with step-by-step guides under `phases/`. |
| Spikes | S1 QLever (GO except text freshness: NO-GO, overlay fallback), S2 pycrdt-websocket (GO), S3 projection (GO, ADR-0018), S4 SHACL (GO), S5 Canvas Panel (GO with conditions), S6 bootstrap (GO: 1M records in 10 min) done. Reports in `spikes/`. |
| Next action | Open issues in milestone order; see the progress board and the GitHub milestones. Steps without unmet dependencies may start before the previous phase's tracking issue closes when they do not depend on its spike results. |
| GitHub issues | One issue per guide step plus one tracking issue per phase, created in dependency order with labels `phase-N`, `difficulty:S/M/L/XL`, `area:*`, and `critical-model`. Tracking issues: Phase 0 #13, Phase 1 #36, Phase 2 #57, Phase 3 #71, Phase 4 #91. Each step issue lists its dependencies; work them in issue-number order within a phase. |

### Progress board

Tick a step only when its **Verify** block passes, CI is green, and the commit exists. Add the PR number, and close the step's GitHub issue in the same PR (`Closes #N`).

| Phase | Steps done | Notes |
| :-- | :-- | :-- |
| 0 — Foundations & spikes | 12 / 12 | Complete; tracking issue #13 closed. |
| 1 — Core authoring loop | 22 / 22 | Complete; tracking issue #36 closed 2026-11-25. Last steps: 1.22 scale gate #164 (autocomplete target relaxed to 250 ms by the owner, #165), 1.19a #163, 1.19b #173. Follow-ups #150, #151, #154, #171, #176 merged; core review of edit → validate → publish → sync #178 (#180, #182, #183). Carried forward: #179 (Phase 3), #181 (Phase 2). |
| 2 — Curation, vocabularies, scale | 19 / 20 | 2.1 merged (#140); 2.2 Value Set enforcement (#185); 2.3 pickers and classification cards (#186); 2.4 Vocabulary Manager (#187); #175 a profile slot for every model property (#188); 2.5 backlinks and delete protection (#190, contract #189; closes #181); 2.6 merge and unmerge (#192, contract #191; referrer limit 250, batched bulk merge later #196); 2.7 faceted search and command palette (#227); 2.8 grid view and batch find-and-replace (#233, ADR-0049; no contract, covered by a Fable review); 2.9 comments, watchlists, notifications, Review Inbox (#241, contract #237, ADR-0050); pattern widgets Wave 1: production with contributors (#238, ADR-0051), identifier assigner and dimension part measured (#242, ADR-0052); 2.10 clone and starter templates (#246); 2.11 Entity Workbench drag-and-drop (#249); 2.12 URL/IIIF introspection, SSRF egress policy, Canvas Panel and WKT map editor (#254, ADR-0054; Fable review fixed two DoS paths, a deny-list bypass and remote-id trust); 2.13 Mermaid record diagram (#251); 2.15 batch import CLI and Batch Staging Wizard (#267, contract #259, ADR-0056; Fable review fixed four input defects); 2.14 Sidecar Dataset Manager (#261, ADR-0057; samples only, full loads are owner actions); 2.16 ActivityStreams change feed and Memento (#255, ADR-0055); 2.18 blue/green QLever rebuild with watermark replay (#279, contract #264, ADR-0059; Fable review: no publish lost across the swap, two resume fixes; systemd follow-up #285); 2.19 backups (pgBackRest config, backup and restore-check jobs, LOUD export; #276, ADR-0063; real-pgBackRest check is an owner action); 2.17 system settings, health, metrics, maintenance mode and public SPARQL proxy (#263, ADR-0058; Fable review fixed a SERVICE bypass and token handling); contracts for 2.15 (#259, ADR-0056) and 2.18 (#264, ADR-0059); Grid batch-publish race and flaky tests (#243, #245); publisher names (#216, #229); single-binding Value Set claims (#212, #230, ADR-0048); SHACL shapes for every class from the schema and the ontology (#217, #248, ADR-0053; Fable review fixed a literal misread as a type triple); Value Sets for digital-object, place, group, concept, activity and set types (#213, #232); owner decisions of 2026-12-02: validate checks what publish checks (#214, #223, contract 1.10b) and crdt-ws refuses unprojectable updates (#215, #225, contract 1.8b; crafted-update follow-up #226); pattern widgets Wave 2: texts (LinguisticObject profile, publication and language, #204, #266, ADR-0060), visual works (VisualItem profile, depiction and rights, #205, #270, ADR-0061), find spots and IIIF standards (#274, ADR-0062); Wave 2 done; Wave 3: provenance events with acquisitions, payments and transfers of custody (#277, ADR-0064); people and groups: life events, professional activity and membership (#282, ADR-0065); exhibitions with concept, objects and venues (#283, ADR-0066); uncertain and former attributions (#286, ADR-0067); typical members of sets, name parts and periods (#290, ADR-0068); Waves 1–3 done (condition/conservation and an Event profile left as follow-ups; the schema-driven long tail remains); editor coverage of every schema construct, per class, tracked in #197 (ranking in `docs/pattern-ranking.md`); 2.20 scale gate is partial: the 3M run on a LUX sample missed all four targets (#310, report `docs/perf/phase-2-load.md`; issues #304, #305, #306), the 10M run is still owed; the owner's performance plan of 2026-12-23 comes before Phase 3: quick fixes (#312, ADR-0071; closes #302, #303, #309), a measurement spike, autocomplete from Postgres (#304), the search redesign (#305), then 3M and 10M again; one lineage for crdt-ws rooms (#226, #308, contract 1.8c #300, ADR-0070; Fable review added tests for seven untested guards, owner question B46); a designed look and feel (#314, #317, ADR-0072); QLever defaults sized for the development Mac (#313); |
| 3 — Semantic search & agents | 0 / 13 | |
| 4 — Explorers, translation, admin | 0 / 19 | |

Detailed per-step checkboxes live at the bottom of each phase guide (Exit Checklist) and in each step's **Verify**.

## 2. Reading order for a new agent

1. `README.md` (this file).
2. `glossary.md` — vocabulary used everywhere else.
3. `conventions.md` — layout, naming, testing, commits, the model-tier policy (§10), and what to do when stuck (§8).
4. `decisions/REGISTER.md` — every decision in one table. If you are about to choose between options, check here first; the choice has probably been made.
5. `implementation_phases.md` — the roadmap and why the order is what it is.
6. The guide for the phase you are working on, under `phases/`. Read its "Read first" line; it names the `spec/` sections that are the specification for that phase.
7. `reuse_map.md` when a step says to vendor or copy from an adjacent repository.

## 3. Document map

| Path | What it is |
| :-- | :-- |
| `spec/README.md` and `spec/*.md` | The design, split by topic. Section numbers (§) are preserved from the original design document; guides cite them as "spec §3.2". |
| `spec/api-index.md` | Generated index of every endpoint, WebSocket route, MCP tool, and CLI command with the guide step that builds it. |
| `decisions/REGISTER.md` | Consolidated decision register (architecture, editing, validation, UI, security, tooling). |
| `decisions/NNNN-*.md` | Architecture Decision Records. `0001`–`0015` and `0017` are Accepted; `0016` is Proposed and is finalized in Phase 3 Step 3.3. |
| `implementation_phases.md` | Roadmap: phases, exit criteria, cross-phase workstreams, what is deliberately late. |
| `contracts/` | Contracts for critical steps, written by the larger model before Opus implements them (conventions §10). |
| `phases/phase-0-foundations.md` | Monorepo, CI, schema, golden corpus, six spikes. |
| `phases/phase-1-core-loop.md` | Records, RDF layer, projection, labels, API, auth, CRDT rooms, validation, publish, sync, bootstrap, autocomplete, revisions, reaper, frontend foundation, editor, reader, scale gate. |
| `phases/phase-2-curation-vocab-scale.md` | Vocabulary registry and manager, backlinks, merge/unmerge, search, grid, batch, comments/inbox, workbench, introspection proxy, Mermaid, sidecars, import wizard, activity stream, ops baseline, blue/green rebuilds, backups, 10M gate. |
| `phases/phase-3-semantic-agents.md` | Embeddings, hybrid search, vector SERVICE, agent governance, MCP server and tools, jobs, proposals and merge review, sweeps, QA, reconcile service, LLM adapter, chat. |
| `phases/phase-4-explorers-translation-admin.md` | ResultSet contract, graph/map/timeline explorers, query builder, YASGUI, LLM routing, i18n pipeline, data translation, split, reclassify, inverse links, smart paste, rebase modal, admin control plane, webhooks, exports, hardening. |
| `glossary.md` | Terms. |
| `conventions.md` | Engineering rules and the model-tier policy. |
| `agent-workflow.md` | The exact procedure an implementing agent follows for one issue: isolation slots, local environment, PR and merge rules. |
| `design.md` | Look and feel of the web UI: tokens, contrast, shared class lists, how to add a screen that matches. |
| `dev-setup.md` | Signing in during development: the `LAE_DEV_USER` bypass, OIDC login (native Keycloak or any IdP), GitHub login (OAuth App), granting roles, Personal Access Tokens. |
| `reuse_map.md` | What to take from the adjacent repositories, file by file. |
| `spikes/` | Created in Phase 0. One report per spike with GO / NO-GO. |
| `questions.md` | Created on first use. Questions for humans, with the step number. |
| `old/` | Superseded documents. Never implement from them. |

## 4. Rules that override everything else

- **Build what the spec says.** If the spec is silent, choose the simplest lossless option and write an ADR. If the spec looks wrong, write a *proposed* ADR and a question; do not edit the spec and do not build the alternative.
- **Critical steps need the larger model** (conventions §10). The banner in the guide is authoritative.
- **Round-tripping is a hard gate.** `tests/test_roundtrip.py` over the whole corpus must pass before any PR that touches `lae.projection`, `lae.rdf`, or the frontend path ops merges.
- **Never import adjacent repositories as packages.** Vendor files with a source header (conventions §8).
- **Never modify the adjacent repositories.** They are read-only inputs listed below.
- **Update this file's progress board** in the same PR that completes a step.

## 5. Adjacent repositories (read-only)

| Path | Contents |
| :-- | :-- |
| `/Users/rs2668/Development/linked-art/linked.art` | Linked Art model documentation; the 211 example records under `docs/example/`; the `@context` under `docs/ns/v1/`. |
| `/Users/rs2668/Development/linked-art/json-validator` | Linked Art JSON Schema (Draft 7) under `schema/`. |
| `/Users/rs2668/Development/linked-art/linkedart-parser` | Natural-language-to-Linked-Art service: deterministic builder, extraction schemas, reconciliation pattern, local AAT CSV. |
| `/Users/rs2668/Development/lux/data-pipeline` | LUX ingestion pipeline: source loaders, LMDB reconciliation indexes, identity resolution, merge rules. |
| `/Users/rs2668/Development/lux/qlever-middletier` | LUX QLever middle tier: SPARQL client and builder, Qleverfile, vector SPARQL SERVICE sidecar, embedding code. |
| `/Users/rs2668/Development/lux/qlever-dev` | QLever source (upstream master), the reference for native builds; development uses Homebrew QLever 0.7.0 (its index format differs from 0.6.0, so older indexes must be rebuilt). |
| `/Users/rs2668/Development/lux/instance/data/merged.lmdb` | Full LUX dataset (about 44 million merged Linked Art records) as an LMDB: database `data` maps a 16-byte UUID to zlib-compressed JSON. Open it read-only with `lock=False`; never write to it or copy it. Source for realistic scale tests (Step 2.20) and corpus sampling; `scripts/load/sample_lux_lmdb.py` draws a sample. The earlier JSONL export under `lux/dataset/jsonl/` no longer exists. |
| `/Users/rs2668/Development/llm/chai-engine` | LLM workflow engine: LiteLLM request handling, usage accounting, JSON repair, append-only correction rows. |

Local tooling already installed on the development machine: Postgres.app (with `vector` and `pg_trgm`), Homebrew `qlever` and `qlever-control` 0.6.0. See Phase 0 Step 0.3 for the native setup.
