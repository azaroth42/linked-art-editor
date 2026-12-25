# Contracts for critical steps

Each critical step (issue labelled `critical-model`) gets a contract here, written by a Fable/Mythos-class model and merged before implementation starts (`docs/conventions.md` §10). File name: `<step-id>-<slug>.md`, e.g. `1.10-publish.md`.

A contract contains, in this order:

1. **Scope:** which modules and functions are *core* (reviewed line by line) and which are scaffolding.
2. **Interfaces:** public functions, signatures, request and response shapes, and structured error codes.
3. **Invariants:** what must always hold (locking order, atomicity, idempotency, ownership, ordering, crash safety), each stated so a test can check it.
4. **Failure modes:** every way the operation can fail and what the caller sees.
5. **Required tests:** a named list, each with the property it proves; the implementation PR must contain all of them.
6. **Out of scope / later steps:** what not to build now.

The Opus implementer builds to the contract and stops to report if the contract is wrong. The larger-model reviewer checks the core against it and merges.

## Later than the step contracts

Contracts that change something already built carry the step they belong to plus a letter. The table also lists the contracts of Phase 3.

| Contract | Issue | Subject |
| :-- | :-- | :-- |
| `1.8c-one-lineage.md` | #226 | one lineage for `crdt-ws` rooms (ADR-0070) |
| `1.8d-room-batching.md` | #179 | batched writes for `crdt-ws` rooms (ADR-0075) |
| `1.19c-language-and-equivalents.md` | #368 | one language order; concepts recognised through `equivalent`; a user's languages (ADR-0082) |
| `2.20c-postgres-autocomplete.md` | #304 | autocomplete from PostgreSQL names tables (ADR-0073) |
| `2.20d-search-flattened.md` | #305, #318, #306 | faceted search on flattened triples; one update per batch (ADR-0074) |
| `3.4-agent-identities.md` | #61 | agent service accounts, audit log, limits, circuit breaker (ADR-0083). Proposed: waits for the owner |
| `3.7-agent-jobs.md` | #64 | `agent_jobs`: the queue for requested work, leases, a row per item (ADR-0084). Proposed: waits for the owner |
