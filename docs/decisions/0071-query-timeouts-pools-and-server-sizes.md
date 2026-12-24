# ADR-0071: Query timeouts, database pools, QLever sizes and the priority of a rebuild

**Status:** Accepted · **Date:** 2026-12-23 · **Decided by:** Rob Sanderson (scope, 2026-12-23); the values by Claude Opus as implementer of issues #302, #303, #309 and part of #306 (Rob Sanderson may override; owner-questions B45) · **Recorded by:** Claude · **Amends:** ADR-0056 item 7 (the index of the duplicate check), ADR-0059 (how a rebuild's export and build run)

## Context
The 3M-record run (`docs/perf/phase-2-load.md`) found four limits that are configuration and plumbing, not query design: QLever ran with the sizes of a laptop and a cache of 200 entries (qlever-control's default); it went on with queries the API had given up on; autocomplete and search kept a database connection while they waited for QLever, so 15 of them blocked every other request; and a rebuild's export took every CPU of the host that serves the live index. One label of 3,080 bytes also stopped the bulk load, because a B-tree entry holds at most 2,704 bytes.

## Decision
1. **QLever's sizes are environment variables** read by `deploy/Qleverfile` (`QLEVER_NUM_THREADS`, `QLEVER_MEMORY_FOR_QUERIES`, `QLEVER_CACHE_MAX_SIZE`, `QLEVER_CACHE_MAX_SIZE_SINGLE_ENTRY`, `QLEVER_CACHE_MAX_NUM_ENTRIES`). **Amended 2026-12-23 (owner): the built-in defaults are 14, 32G, 16G, 4G and 10000, sized for the development Mac (18 cores, 128 GB), because nothing runs in production yet; a server sets its own values.** For a server of 8 cores and 32 GB the values are 8, 8G, 4G, 1G and 10000: one thread per core; twice the old memory for twice the threads, so each query has what it had; two servers run at once during and just after a rebuild, so their limits (16 GB) and an index build (about 5 GB at 3M records) leave about 11 GB for PostgreSQL and the page cache. The memory is a limit, not a reservation. 10000 entries is the LUX value: the count fills long before the size. The index a rebuild starts uses the same file and the environment of the process that runs the rebuild.
2. **Every read query of autocomplete, search and the gazetteer carries QLever's `timeout`**, 9.5 s, just under the API's 10 s, so QLever stops the query and answers (429) before the API gives up. Lowering the limit needs no access token. When the server's own limit is lower still, QLever refuses the parameter (403) and the query is sent again without it. `/sparql` already sent it (ADR-0058). Updates never carry it.
3. **The database pool is configurable** (`LAE_DB_POOL_SIZE` 10, `LAE_DB_MAX_OVERFLOW` 15, `LAE_DB_POOL_TIMEOUT` 10 s). `api`, `crdt-ws` and `scheduler` each have one: at most 75 connections together, plus the few that the sync worker, rebuilds and the CLI open themselves, of the 97 a stock PostgreSQL gives ordinary users. An exhausted pool is 503 `LAE-OPS-015` with `Retry-After: 5`.
4. **No connection is held while waiting for QLever** in those three endpoints: `release_connection` ends the read transaction before the wait. PostgreSQL's default isolation already gave each statement its own snapshot, so results do not change.
5. **A rebuild leaves room for the live index:** its export uses half the CPUs (`LAE_QLEVER_REBUILD_EXPORT_WORKERS`), and the export workers and `qlever index` run 10 nice levels lower. The server it starts does not. `lae bootstrap` is unchanged.
6. **The duplicate check's index holds the first 256 characters** of the lower-cased label (migration `0019`), and the query compares that prefix and the whole label. Built and dropped `CONCURRENTLY`.

## Alternatives considered
- **A timeout equal to the API's 10 s:** the API would usually give up first and close the connection.
- **A lower `TIMEOUT` for the whole server:** would also limit the sync worker's updates and the audit.
- **Cancelling by query id over a WebSocket:** a second connection for each query, for the same effect.
- **A semaphore on QLever calls in the API:** changes who waits and who is refused; left to #304–#306.
- **An index on `md5(lower(default_label))`:** also correct and a little smaller; the prefix stays readable and can serve prefix lookups later.
- **Shortening `default_label`:** changes data.

## Consequences
- A query that needs between 9.5 and 10 s is now a 503.
- More searches can wait for QLever at once than before, when the pool limited them: they queue in QLever (and in the API's HTTP client, 100 connections), not in front of publishes.
- Several `api` processes, or larger pools, need a larger `max_connections`.
- `nice` lowers CPU priority only, not disk or memory use, and PostgreSQL's own work for the export is not lowered. On Linux with `kernel.sched_autogroup_enabled=1` it has little effect between systemd services (`deploy/README.md`).
- #306 is only partly solved: updates still share QLever with queries that take up to 9.5 s.
