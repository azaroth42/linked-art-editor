# ADR-0058: System settings, the maintenance gate, the append-only audit log and the public SPARQL proxy

**Status:** Accepted · **Date:** 2026-12-04 · **Decided by:** Claude Opus 5.5 as implementer of Step 2.17 (issue #53), on the orchestrator's brief (gate in front of publish and room writes; no change to publish, rooms, sync or projection) · **Recorded by:** Claude

## Context
Step 2.17 adds the operator's controls: settings changed at run time (`system_settings`), a
read-only maintenance mode, health and metrics, and the public `/sparql` endpoint (register E4).
Maintenance mode must stop writes without touching the publish transaction, room persistence,
epochs, sync replay or projection (conventions §10). `api` and `crdt-ws` are separate processes
that both need the settings. The audit log of administrative actions must not be editable by the
application. `/sparql` is the only public SPARQL entry point and QLever's query endpoint also
accepts `cmd=` and update requests.

## Decision
1. **Settings.** `system_settings(key, value JSONB, version, updated_by, updated_at)` (migration
   `0016`). `lae.settings_store.SettingsStore` validates every key (`SPECS`: `draft_ttl_days`
   1–365, `qlever_rebuild_threshold` ≥ 1,000, `sparql_public_timeout_s` 1–300,
   `sparql_public_rate_limit` 1–100,000 per minute, `egress_allow` / `egress_deny` as
   `lae.net.egress.parse_rules` reads them, `maintenance_mode` boolean, `maintenance_banner` a
   LangMap of ≤ 50 languages × 1,000 characters). A key without a row has its default, which for
   `draft_ttl_days` and the egress lists is the `LAE_*` environment value, so an installation
   behaves as before until an administrator writes a setting (version 0 = default). `set(key,
   value, actor, expected_version=)` locks the row (`SELECT … FOR UPDATE`, or `INSERT … ON
   CONFLICT DO NOTHING` for the first write), refuses a stale version (409 `LAE-OPS-004`), writes
   `version + 1` and one `admin_audit_log` row (`settings.update`, before/after with versions) in
   the same transaction.
2. **Cache and invalidation.** Each process keeps a snapshot for `CACHE_SECONDS` (1 s); a failed
   read keeps serving the last snapshot. The writer drops its own snapshot. After a change of
   `maintenance_mode` or `maintenance_banner`, `api` calls `crdt-ws`'s `POST
   /internal/system/broadcast`, which drops `crdt-ws`'s snapshot at once and relays the state to
   `/ws/system`; if that call fails, `crdt-ws` sees the change within 1 s anyway. The reaper and
   the REST gate read the setting fresh (no cache).
3. **Maintenance mode is a gate, not a drain.** In `api`, every endpoint that writes records
   (publish, discard, create, create from a template, clone, revert to a revision, delete, merge,
   unmerge, batch commit and revert) has a dependency (`lae.ops.maintenance.maintenance_gate`,
   `publish_gate`) after its permission dependency, which reads `maintenance_mode` in a short
   session of its own and answers 503 `LAE-OPS-001` (`Retry-After: 60`) before the endpoint
   starts. In `crdt-ws`, `Room._handle_sync` asks the write gate before `Room.write`; a dropped
   update is neither persisted nor applied nor sent, the socket is told once with the typed
   message `MESSAGE_SYSTEM` (100) `{"type": "maintenance"}`, and when maintenance ends the socket
   is closed with `4100 resync` (on the broadcast, or on its next update) so the reconnect's sync
   step 2 carries the dropped edits (invariant 9). `POST /internal/rooms/{id}/apply` answers the
   same 503. The scheduler's reaper skips its pass. **The race:** a request whose gate ran before
   the setting committed finishes and commits; a room update already inside `Room.write` is
   persisted. Nothing inside a transaction is interrupted. `publishes_in_flight` (`OpsState`,
   `lae_publish_in_flight`, shown by the settings answer and the dashboard) counts the requests
   of this `api` process past the gate, so an operator who needs a quiet database waits for 0.
   Added in review: it counts every gated write, not publishes alone (the names are kept): a
   batch commit writes in several transactions of one request, so a count of publishes read 0
   while it still wrote.
   Reads (`/id`, search, the Public Reader, `/sparql`, `/activity/stream`, validation, opening a
   draft) and the settings themselves stay open.
4. **The audit log is append-only.** `admin_audit_log(id, actor_id, action, target, before,
   after, created_at)`; `UPDATE`, `DELETE` and `TRUNCATE` are revoked from `PUBLIC` and from the
   migrating role, and because the application role owns the table (and is a superuser in CI) a
   `BEFORE UPDATE OR DELETE` row trigger and a `BEFORE TRUNCATE` statement trigger raise
   `insufficient_privilege`. Writers: settings, outbox Retry and Skip, Run Now, and `lae labels
   relabel` (`labels.relabel`, Step 2.14's admin actions connect through
   `lae.admin.audit.write_admin_audit`). A later retention job must drop the triggers in its own
   migration. What this does not give (noted in review): the application role owns the table, so
   it can still disable the triggers, replace their function or drop the table; the log is safe
   from the application's `UPDATE`/`DELETE` statements and from SQL injected into one, not from
   someone who holds the application's database credentials. That needs a migration role that
   owns the tables and a run-time role that does not (`docs/questions.md`, Step 2.17).
5. **Health and metrics.** `/health/ready` adds `sync`: `degraded` (200, listed in `degraded`)
   while the oldest pending event is ≥ 60 s old or an **open** dead letter exists (failed, still
   its record's latest event, not acknowledged with Skip); `error` (503) only when a component
   cannot be checked within 2 s. `GET /metrics` (prometheus-client, its own registry) is served
   only with `Authorization: Bearer <LAE_METRICS_TOKEN>` (constant-time compare, else 401
   `LAE-OPS-011`); without a token it is 404 except under `LAE_ENV=development|test` to a loopback
   peer without `X-Forwarded-For`; the reverse proxy does not route it. The sync worker's own
   listener is unchanged. `lae_http_request_duration_seconds` is labelled with route templates.
   Added in review: an empty `LAE_METRICS_TOKEN` or `LAE_INTERNAL_TOKEN` is read as unset (an
   empty secret equals the credential of a request that sends none).
6. **Dead letters.** Retry never sets the old row `pending`: under the record's row lock, and
   only while the dead letter is the record's latest event, it enqueues one `publish` (active) or
   `delete` (deleted, merged) event `from_version = to_version = version` with `drift_check`
   (contract 1.11 §7.5); Skip writes an audit row only.
7. **The public SPARQL proxy.** `GET`/`POST /sparql`, no authentication, in this order: a token
   bucket per client address (`sparql_public_rate_limit` per minute; `X-Forwarded-For` is read
   only from peers in `LAE_TRUSTED_PROXIES`, taking the rightmost address that is not a trusted
   proxy); one `query` (≤ 64 KiB; an `update` parameter or an `application/sparql-update` body is
   403 at once); a real parse with rdflib's SPARQL 1.1 grammar after expanding `\u` escapes once
   (an escape left after that is refused), on a dedicated thread with a 256 MiB stack and a
   recursion limit of 30,000 (deeper is 400 `LAE-SPARQL-012`): only `SELECT`, `ASK`,
   `CONSTRUCT`, `DESCRIBE` pass, any update form is 403 `LAE-SPARQL-001`, `SERVICE` anywhere is
   403 `LAE-SPARQL-004`. The request to QLever is built from scratch: a form `POST` of `query`
   and `timeout` to `LAE_QLEVER_URL` only, without the access token, cookies or the caller's
   headers, so `cmd=`, `access-token` and update requests cannot pass. Our own timeout equals the
   setting (504), at most 8 queries per process run at once, answers are capped at 16 MiB (502).
   Added in review, each found by trying it against a real QLever or by timing the parser:
   - *A carriage return ends a comment for QLever, not for rdflib.* `#x\r SERVICE <…> {…}\n` was
     one comment to the check and a `SERVICE` QLever ran. A lone CR is now replaced by LF before
     the parse and in the text sent. Because the check rests on both parsers cutting the same
     tokens, a second one refuses any text that has the shape `SERVICE [SILENT] <token> {`
     anywhere, comments and strings included.
   - *The parser thread cannot be stopped.* A 64 KiB arithmetic expression parses for about 7 s,
     longer than the 5 s the caller waits, and every other request queues behind it; one address
     within its rate limit could keep the proxy busy for everyone. The time a parse really took
     beyond 0.25 s is charged to the caller's bucket (one token per 0.1 s, down to `-rate`).
   - *IPv6 clients are counted by their `/64`*, and IPv4-mapped addresses as IPv4.
   - *QLever refuses a `timeout` above its own `default-query-timeout` without the access token*
     (403). The proxy then sends the query once more without `timeout`: a
     `sparql_public_timeout_s` above QLever's limit does not lengthen a query, and no longer
     fails every query.

## Consequences
- An operator who turns maintenance mode on for a restore waits for `publishes_in_flight` = 0
  (per `api` process) before starting; with several `api` processes each must be checked.
- Editors keep editing locally during maintenance; their edits arrive afterwards. A client that
  never reconnects keeps them only in its IndexedDB copy.
- The rate limit is per process; several `api` processes each allow the configured rate.
- Federated queries are not possible through the public proxy (QLever's own `SERVICE` stays
  enabled for the curation services, ADR-0013).
