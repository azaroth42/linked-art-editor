# Sync worker tests (Phase 1 Step 1.11; Step 2.18)

Contract: `docs/contracts/1.11-sync-worker.md` §5, §7.7 for issue #150 (catch-up meets a
`done` event it cannot replay), §8.9 for issue #171 (the live path confirms a rejection with
the probe; exit codes and the systemd unit; `--replay-after` database errors; redaction), and §9.6
for issue #176 (a malformed `LAE_DATABASE_URL` and a metrics port that cannot be bound exit 2), and
§10.6 for issue #178 (failures to connect on a URL that parsed; an event that commits late: test 80 is
in `test_batch.py`, tests 81 and 82 in `tests/bootstrap/test_pipeline.py`).

| File | Tests | Needs |
| :-- | :-- | :-- |
| `test_events.py` | 1–10 | PostgreSQL |
| `test_batch.py` | 11–27; 38–53 (§7: the poisoned world, the probe, dead letters in catch-up, `--failed`); 56–62, 71, 72 (§8: the live probe, refusals, the token across the cut or JSON-escaped) | PostgreSQL |
| `test_replay_property.py` | 28–29; 54 (replaying around dead letters) | nothing (hypothesis, pyoxigraph) |
| `test_qlever_integration.py` | 30–37; 55 (QLever's own rejection in catch-up, and the probe); 63 (the same on the live path; the probe adds no delta); review of #296: the audit reads doubles and large integers as QLever holds and answers them (60 bits, 13 digits) | PostgreSQL and a real QLever 0.7.0 |
| `test_connection_loss.py` | issue #151: how `run` exits on a database error (§3 item 22, §4); 64–70 (§8.5: the three kinds of database error, exit 4, the unit's restart rules, `--replay-after` and `--failed`); 73–76 (§9: a malformed `LAE_DATABASE_URL` exits 2 for every command, an unreachable one 1; a metrics port that cannot be bound exits 2 and is bound only after the lock); 77–79 (§10: a failed TLS handshake, an `InterfaceError` after the socket opened and no host with the session attributes asked for are `sync_database_unreachable`, exit 1) | PostgreSQL |

**Blue/green rebuilds** (Step 2.18, contract `docs/contracts/2.18-qlever-blue-green.md` §5,
tests 1–61; ADR-0059):

| File | Tests | Needs |
| :-- | :-- | :-- |
| `test_rebuild_build.py` | 1–5 (export watermark, drafts, sidecar graphs, nothing live changes before the swap) | PostgreSQL |
| `test_rebuild_replay.py` | 6–16 (settled horizon, replay, `replayed_through`, blocked events, green checks) | PostgreSQL |
| `test_events_built_through.py` | 17–22 (translation with `built_through`: first touch, dead letters, owned subjects) | PostgreSQL |
| `test_rebuild_swap.py` | 23–27 (one transaction, lock order, retry, refusals, the watermark) | PostgreSQL |
| `test_rebuild_worker.py` | 28–33 (the generation check in every recording transaction, switching targets); review of #279: a batch in flight across a swap and a rollback to its URL | PostgreSQL |
| `test_rebuild_no_loss.py` | 34–35 (the oracle across the swap; 40 fixed random schedules) | PostgreSQL |
| `test_rebuild_rollback.py` | 36–39 | PostgreSQL |
| `test_rebuild_process.py` | 40–48 (lock, resume after a crash, stop requests, stopping servers, directories); review of #279: a crash between the build and its record | PostgreSQL |
| `test_rebuild_interlocks.py` | 49–51 (sidecar loads, bulk loads, `build_index`); review of #279: the sidecar check of a rebuild resumed in `exporting` | PostgreSQL |
| `test_rebuild_trigger.py` | 52–53 (the threshold rule, the admin endpoints) | PostgreSQL |
| `../curation/test_referrers.py` | 54–55 (delete protection across a swap) | PostgreSQL |
| `test_active.py` | 56–57 (every live client from the active index; an unreadable row) | PostgreSQL |
| `test_rebuild_audit.py` | 58 (the nightly audit) | PostgreSQL |
| `test_rebuild_qlever_integration.py` | 59–61; issue #293 (integers QLever cannot hold: build, update, audit, rebuild); issue #311 (a sidecar load with `--no-graph` and a managed index) | PostgreSQL and a real QLever 0.7.0; **local only** |

`rebuild_support.py` holds the `world` fixture: `FakeControl` (an `IndexControl` whose `build`
parses the export into a `pyoxigraph.Store` and whose servers are stores registered under their
port), recording clients over those stores, a patched clock, and helpers to publish, run the
worker, rebuild, swap and compare an index with the oracle (every active published record's
latest stored lines, nothing else, plus the live sidecar graphs).

The rebuild integration tests need a second port, `LAE_TEST_QLEVER_GREEN_PORT`, and a directory
for the indexes, `LAE_TEST_QLEVER_DIR`; they refuse (fail, not skip) ports 7010 and 7020 and stop
only the servers they started, by name and port. For slot `N`:

```sh
LAE_TEST_DATABASE_URL=postgresql+asyncpg://localhost:5432/lae_i<N>_test \
LAE_TEST_QLEVER_PORT=70<NN> LAE_TEST_QLEVER_GREEN_PORT=71<NN> LAE_TEST_QLEVER_DIR=/tmp/lae-i<N> \
LAE_REQUIRE_QLEVER=1 uv run pytest -m integration tests/sync/test_rebuild_qlever_integration.py -q -rs
```

**Search triples and combined updates** (contract `docs/contracts/2.20d-search-flattened.md` §7;
ADR-0074). The tests above now run on both graphs: `held_by`, `expected_of` and `assert_exact`
compare the records' own triples and their search triples.

| File | Tests | Needs |
| :-- | :-- | :-- |
| `../rdf/test_search_form.py` | 1–5 | nothing |
| `test_index_update.py` | 7–9 (the modes, the text, `combine`: every batch over a small universe, and random updates and histories) | nothing (hypothesis, pyoxigraph) |
| `test_combine_qlever.py` | 9 and 34 on QLever; `LAE_TEST_COMBINE_SEED` and `LAE_TEST_COMBINE_CASES` choose the cases | PostgreSQL and a real QLever; **local only** |
| `test_combine_spellings_qlever.py` | 9 on QLever where the model does not reach: subjects several records write, and two spellings of one value (the exception of §2.3); the same two variables | PostgreSQL and a real QLever; **local only** |
| `test_graph_scope_qlever.py` | 34 further: each operation touches only its graph, also beside a sidecar graph; the graphs `/sparql` names hide the search graph (29 on QLever); the audit's range of IRIs | PostgreSQL and a real QLever; **local only** |
| `test_search_qlever.py` | 32, 33, 36: search and counts against a Python evaluation over sample records (`../search/support.py`), once built and once written by the worker; a word published a moment ago; prefixes in many scripts. `LAE_TEST_SEARCH_STRIDE` (default 20) takes every n-th of 6,048 searches | PostgreSQL and a real QLever; **local only** |
| `test_transport.py` | 28 | nothing |
| `test_search_version.py` | 10–11 | PostgreSQL |
| `test_rebuild_replay.py`, `test_rebuild_audit.py` | 12, 14; 16 | PostgreSQL |

`combine_support.py` draws the updates and histories from a `random.Random`, so CI and QLever see
the same kind of cases. `conftest.localized` rewrites what pyoxigraph understands differently: the
name of QLever's default graph, and a range of IRIs.

**The poisoned world** (`test_batch.poisoned_world`, contract §7.7): three records published and
processed live; record R's version 2 adds a marker literal and version 3 removes it. The
watermark is then lowered and the client rejects every update that contains the marker, so
catch-up meets a `done` event it cannot replay. The recording client keeps `acknowledged` (the
updates that did not raise) besides `sent`; a behaviour tells a probe by
`sparql == PROBE_UPDATE`. `logged` (in `conftest.py`) captures the worker's JSON log lines.

The QLever tests skip, with a reason, when `qlever` (qlever-control) or `qlever-index` is not on
`PATH` or `LAE_TEST_QLEVER_PORT` is unset. With `LAE_REQUIRE_QLEVER=1` they fail instead of
skipping.

## Running the QLever tests locally

Install QLever 0.7.0 from Homebrew (`deploy/QLEVER_VERSION`; Homebrew 7 needs the tap trusted):

```sh
brew tap qlever-dev/qlever && brew trust qlever-dev/qlever && brew install qlever-dev/qlever/qlever
qlever-server --version   # qlever-server v0.7.0
```

Then, from `backend/`, with your slot's test database and QLever port (`docs/agent-workflow.md`
§3; slot `N` uses `lae_i<N>_test` and port `7000+N`):

```sh
LAE_TEST_DATABASE_URL=postgresql+asyncpg://localhost:5432/lae_i<N>_test \
LAE_TEST_QLEVER_PORT=70<NN> LAE_REQUIRE_QLEVER=1 \
uv run pytest -m integration tests/sync -q -rs
```

Each test builds a fresh index in a temporary directory with `deploy/Qleverfile`, serves it on
that port with a random access token, and stops exactly that server afterwards
(`lae.bootstrap.index.stop_command`). Never run a bare `qlever stop`: it stops every QLever on
the machine. The port must be free when the run starts.
