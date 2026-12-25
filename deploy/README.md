# Native installation and operation

Everything runs natively on the host; there is no container setup. Three kinds of process make up
an installation:

| Process | Development | Production |
| :-- | :-- | :-- |
| PostgreSQL 16+ with `vector`, `pg_trgm`, `btree_gin` | an already-running server (Postgres.app, Homebrew, or the distribution package); `make up` creates the database and extensions but never starts or stops the server | the distribution's `postgresql` service |
| QLever (`qlever-server`) | `make up` / `make down`, through qlever-control and `deploy/Qleverfile` | `systemd/qlever.service` |
| `lae` processes: `api`, `crdt-ws`, `sync-worker`, `scheduler` | `make run` (honcho with `deploy/Procfile`) | `systemd/lae-<name>.service` |

Later phases add `embedder`, `reconcile`, and `llm` (commented out in `Procfile` until their
`lae` sub-commands exist). `lae api` serves the HTTP API on `LAE_API_HOST:LAE_API_PORT` (default
`127.0.0.1:8000`). `crdt-ws`, `sync-worker`, and `scheduler` are built in Phase 1 Steps 1.8, 1.11,
and 1.15; until then each prints the step that builds it and exits with status 3, so honcho stops
`make run` at once. Run `uv run --project backend lae api` on its own in the meantime.

`lae scheduler` runs periodic jobs (Phase 1: the hourly draft reaper, which discards drafts idle
for `LAE_DRAFT_TTL_DAYS`, default 5, through `crdt-ws` at `LAE_CRDT_WS_URL` with
`LAE_INTERNAL_TOKEN`). Each job takes a PostgreSQL advisory lock while it runs, so a second
scheduler never runs the same job at once; each records its last run in `sync_state` under
`job:<name>` (`last_run`, `last_status`, `duration`, `last_error`, `result`, `next_run`). On
`SIGTERM` it lets running jobs finish their current item (up to 30 s) and exits 0.

Every `lae` process writes JSON log lines to stdout (journald in production), with `request_id`
on every line of an HTTP request; `LAE_LOG_LEVEL` sets the level (default `info`). Probes:
`GET /health/live` is always 200; `GET /health/ready` is 200 when PostgreSQL and (if
`LAE_QLEVER_URL` is set) QLever answer, else 503 with the failing components in `failing`.

## Files

| Path | Purpose |
| :-- | :-- |
| `Qleverfile` | qlever-control configuration: index `lae`, `TEXT_INDEX = none` (search has words of its own, ADR-0074), `PERSIST_UPDATES = true`, `ENABLE_METRICS = true` (Prometheus `/metrics`, token required), `SYSTEM = native`. Reads `QLEVER_PORT`, `QLEVER_INPUT_FILES`, `LAE_QLEVER_ACCESS_TOKEN` and the sizes in "Sizing QLever". |
| `postgres/init.sql` | Creates the `vector`, `pg_trgm`, and `btree_gin` extensions (idempotent). |
| `Procfile` | Process list for `make run` (honcho). |
| `systemd/` | Unit templates: `lae-api`, `lae-crdt-ws`, `lae-sync-worker`, `lae-scheduler`, `qlever`; `lae-backups.conf`, the drop-in that lets `lae-api` and `lae-scheduler` run pgBackRest through `sudo`. |
| `pgbackrest/` | `pgbackrest.conf` (stanza `lae`, local repository, S3 commented) and `postgresql-archive.conf` (WAL archiving); see "Backups (pgBackRest)". |
| `QLEVER_VERSION` | The QLever binary this repository was verified with, and the reference source commit. |
| `data/` | Default development index directory (`QLEVER_DIR`); not committed. |

## Install on macOS (Apple Silicon)

**PostgreSQL**, either of:

- [Postgres.app](https://postgresapp.com/) (PostgreSQL 18; `vector`, `pg_trgm`, and `btree_gin` are
  bundled). Start it from the app, then put its client tools on `PATH` (for example in
  `~/.zprofile`):

  ```sh
  export PATH="/Applications/Postgres.app/Contents/Versions/latest/bin:$PATH"
  ```

  The Makefile finds these tools by itself when Postgres.app is installed.
- Homebrew (the `pgvector` formula is built for `postgresql@17` and `postgresql@18`):

  ```sh
  brew install postgresql@18 pgvector
  brew services start postgresql@18
  export PATH="$(brew --prefix postgresql@18)/bin:$PATH"   # postgresql@18 is keg-only
  ```

**QLever** from the `qlever-dev/qlever` tap. The `qlever` formula installs `qlever-index`,
`qlever-server`, and qlever-control's `qlever` CLI (formula `qlever-control`):

```sh
brew tap qlever-dev/qlever
brew install qlever
qlever-server --version   # compare with deploy/QLEVER_VERSION
```

## Install on Debian and Ubuntu

**PostgreSQL 16 with pgvector** from the PostgreSQL project's apt repository (PGDG). `pg_trgm` and
`btree_gin` ship with the server package.

```sh
sudo apt install -y postgresql-common
sudo /usr/share/postgresql-common/pgdg/apt.postgresql.org.sh
sudo apt install -y postgresql-16 postgresql-16-pgvector
```

For development, give your login a superuser role so that `make up` can create the database and
the extensions: `sudo -u postgres createuser --superuser "$USER"`.

**QLever** from its native packages (amd64; see [docs.qlever.dev](https://docs.qlever.dev/quickstart/)):

```sh
sudo apt update && sudo apt install -y wget gpg ca-certificates
wget -qO - https://packages.qlever.dev/pub.asc | gpg --dearmor | sudo tee /usr/share/keyrings/qlever.gpg > /dev/null
echo "deb [arch=amd64 signed-by=/usr/share/keyrings/qlever.gpg] https://packages.qlever.dev/ $(. /etc/os-release && echo "${UBUNTU_CODENAME:-$VERSION_CODENAME}") main" | sudo tee /etc/apt/sources.list.d/qlever.list
sudo apt update && sudo apt install -y qlever
qlever-server --version   # compare with deploy/QLEVER_VERSION
```

If the `qlever` CLI is not on `PATH` afterwards, install qlever-control with `pipx install qlever`.
On other architectures, build `qlever-index` and `qlever-server` from source
([ad-freiburg/qlever](https://github.com/ad-freiburg/qlever), CMake), put them on `PATH`, and install
qlever-control with `pipx install qlever`. Record the commit you built in `QLEVER_VERSION`.

## Development

Prerequisites: PostgreSQL running, QLever installed, `make setup` done (see the root README).

```sh
make up     # create the database + extensions if missing; build an empty QLever index if missing; start QLever
make run    # run the lae processes from deploy/Procfile (Ctrl-C stops them)
make logs   # follow the QLever server log
make down   # stop QLever (PostgreSQL and the database stay)
```

`make up` is idempotent and prints the `LAE_*` settings for the `lae` processes. Put them in a
`.env` file in the repository root (not committed); honcho loads it for `make run`.

`qlever-server` listens on all interfaces (QLever has no bind option). On an untrusted network,
keep the macOS firewall on or block the QLever port.

Every port, database name, and directory can be overridden from the environment or on the `make`
command line:

| Variable | Default | Used for |
| :-- | :-- | :-- |
| `PGHOST` | unset (default Unix socket) | PostgreSQL host or socket directory (read by `psql`, `createdb`, `pg_isready`) |
| `PGPORT` | `5432` | PostgreSQL port |
| `PGUSER` | unset (your login) | PostgreSQL role |
| `LAE_DB` | `lae` | database created by `make up` |
| `QLEVER_PORT` | `7010` | QLever port; `make down` stops only the server on this port |
| `QLEVER_DIR` | `deploy/data/qlever` | QLever index directory |
| `QLEVER_INPUT_FILES` | `*.nt` | N-Quads or N-Triples (plain or gzipped) for a new index, relative to `QLEVER_DIR` |
| `LAE_QLEVER_ACCESS_TOKEN` | unset | token for SPARQL Update; without it QLever is read-only |
| `PG_BIN` | Postgres.app's `bin` if installed | directory of `psql`, `createdb`, `pg_isready` |
| `QLEVER` | `qlever` | qlever-control executable |

`make up` also takes the sizes of the next section, but does not read `.env`. When you keep them
there for `make run`, start QLever with the same values: `set -a; . ./.env; set +a; make up`.

### Sizing QLever

`deploy/Qleverfile` reads the server's sizes from the environment (ADR-0071). The table gives the
built-in defaults and the values for a server of 8 cores and 32 GB that also runs PostgreSQL and
the `lae` processes.

| Variable | Default (development Mac) | 8-core, 32 GB server | Small laptop | Meaning |
| :-- | :-- | :-- | :-- | :-- |
| `QLEVER_NUM_THREADS` | `14` | `8` | `4` | queries answered at the same time; about one per core |
| `QLEVER_MEMORY_FOR_QUERIES` | `32G` | `8G` | `4G` | the most memory the server may use for queries and the cache together (a limit, not a reservation); a query that needs more fails |
| `QLEVER_CACHE_MAX_SIZE` | `16G` | `4G` | `2G` | the part of it the result cache may fill |
| `QLEVER_CACHE_MAX_SIZE_SINGLE_ENTRY` | `4G` | `1G` | `1G` | the largest single result kept |
| `QLEVER_CACHE_MAX_NUM_ENTRIES` | `10000` | `10000` | `10000` | results kept; one search uses several |
| `QLEVER_VOCABULARY_TYPE` | `on-disk-compressed` | `on-disk-compressed` | `on-disk-compressed` | how an index is **built**: where it keeps its strings. `in-memory-compressed` answered 22 % more searches for 12.3 GB more memory at 5.3M records (spike, `docs/spikes/2026-12-perf-qlever.md`). An existing index keeps the type it was built with |

**The defaults are sized for the development Mac (18 cores, 128 GB), not for a server** (owner
decision 2026-12-23: nothing runs in production yet). On a production host set the values
explicitly; the 8-core column is the starting point ADR-0071 worked out.

**Facet counts share these threads.** Each `api` process asks QLever for at most
`LAE_SEARCH_FACET_SLOTS` counts at the same time (default 4, ADR-0074); further ones wait, and a count
that is not there after five seconds is left out and named on the search page. Keep *number of `api`
processes × `LAE_SEARCH_FACET_SLOTS`* at or below a third of `QLEVER_NUM_THREADS`, and at least 1, so
that threads stay free for result pages, updates and `/sparql`: with 14 threads 4 for one process, or
2 each for two; with 8 threads 2 for one process.

During a blue/green rebuild, and until the previous index is stopped, two servers run at once, and
the index build needs about 5 GB: plan for twice `QLEVER_MEMORY_FOR_QUERIES`. For comparison, LUX
runs 20 threads, 80G, 70G and 10000 entries on its own large host. Changes apply when QLever is
restarted. The index a rebuild starts reads the environment of the process that runs the rebuild,
so set the variables where both see them: `/etc/lae/lae.env` in production, and the shell in which
you run `lae qlever rebuild` by hand.

Several stacks can share one machine, for example a second one on its own database and port:

```sh
make up   LAE_DB=lae_i3 QLEVER_PORT=7003 QLEVER_DIR=/tmp/lae-i3/qlever
make down QLEVER_PORT=7003
```

The index starts empty: `qlever get-data` only creates an empty `lae-empty.nt`. To rebuild from
other N-Triples, stop QLever, empty the index directory, and run `make up` with
`QLEVER_INPUT_FILES` pointing at the files (plain or gzipped; relative to the index
directory). From Phase 1 on, `lae bootstrap` builds the index from Postgres:

```sh
cd backend
uv run lae bootstrap aat-labels --csv <aat_dataset.csv>    # AAT labels (Phase 1 sidecar stand-in)
uv run lae bootstrap load --input <dir-or-jsonl>           # records, labels, aliases, findings (COPY)
uv run lae bootstrap export-nt --out /data/export.nt.gz     # records + sidecar labels as N-Quads
uv run lae bootstrap build-index --nt /data/export.nt.gz --dir <fresh index dir>
```

`build-index` builds in a fresh directory, starts the server with `--persist-updates` on the
port of `LAE_QLEVER_URL` (with `LAE_QLEVER_ACCESS_TOKEN` for updates), records the watermark in
`sync_state`, and prints the command that stops exactly that server. Each command prints a JSON
summary; records that were not loaded are listed in a JSON Lines report. Timings:
`docs/spikes/S6-bootstrap.md`.

`load` gives every record that arrives with a URI from elsewhere a new `<LAE_BASE_URI><uuid>` URI
and keeps the old one in `record_aliases` (ADR-0030), so set `LAE_BASE_URI` before the first
load. Labels loaded before the records let `load` strip the `_label` of references to them. A
record that fails JSON Schema is loaded and listed in `qa_findings`; one that cannot be written
to RDF is rejected. Loading the same input again writes nothing. After an interrupted `load`,
or after loading more labels, run `uv run lae bootstrap rewrite-refs`; after any `load` or
`rewrite-refs` on a database that already has an index, run `export-nt` and `build-index` again.
`export-nt` may run while editors publish: it waits (milliseconds) until no publish is half-way,
so that every outbox event up to its watermark is in the export and the sync worker replays the
rest. If a transaction keeps `outbox_events` busy for 30 s it stops with an error; run it again.
Old URIs on the editor's own host are redirected by the `api` process: route requests that match
nothing else to it. Old URIs on another host must be redirected there
(`SELECT alias_uri, record_id FROM record_aliases` gives the map).

To run qlever-control by hand, work in the index directory and pass the Qleverfile:

```sh
cd deploy/data/qlever
qlever --qleverfile ../../Qleverfile status
```

## Production with systemd

The unit templates in `systemd/` assume this layout; adjust paths and the user if yours differs.

| Path | Contents |
| :-- | :-- |
| `/opt/lae` | a checkout of this repository |
| `/opt/lae/backend/.venv` | the backend environment (`uv sync --locked --no-dev`) |
| `/var/lib/lae/qlever` | the QLever index directory |
| `/etc/lae/lae.env` | `LAE_*` settings and `QLEVER_PORT`, readable by the `lae` group only |
| user and group `lae` | runs every unit |

1. Install PostgreSQL and QLever as above, plus [`uv`](https://docs.astral.sh/uv/).
2. Create the user, directories, and backend environment:

   ```sh
   sudo useradd --system --home-dir /var/lib/lae --create-home --shell /usr/sbin/nologin lae
   sudo git clone https://github.com/azaroth42/linked-art-editor.git /opt/lae
   sudo chown -R lae:lae /opt/lae
   sudo -u lae sh -c 'cd /opt/lae/backend && uv sync --locked --no-dev'
   sudo install -d -o lae -g lae /var/lib/lae/qlever
   ```

3. Create the database and extensions (`vector` needs a superuser):

   ```sh
   sudo -u postgres createuser lae
   sudo -u postgres createdb --owner lae lae
   sudo -u postgres psql -d lae -f /opt/lae/deploy/postgres/init.sql
   ```

4. Write `/etc/lae/lae.env` (`sudo install -d -m 0750 -g lae /etc/lae`, then the file with mode
   `0640`, owner `root`, group `lae`):

   ```sh
   LAE_ENV=production
   # Unix socket with peer authentication (Debian default); or give `lae` a password and use TCP.
   LAE_DATABASE_URL=postgresql+asyncpg://lae@/lae?host=/var/run/postgresql
   LAE_QLEVER_URL=http://localhost:7010
   LAE_QLEVER_UPDATE_URL=http://localhost:7010
   QLEVER_PORT=7010
   LAE_QLEVER_ACCESS_TOKEN=<output of: openssl rand -hex 32>
   # QLever's sizes ("Sizing QLever" above); used by qlever.service and by every rebuild.
   # Set these on a server: the built-in defaults are for the 128 GB development Mac.
   QLEVER_NUM_THREADS=8
   QLEVER_MEMORY_FOR_QUERIES=8G
   QLEVER_CACHE_MAX_SIZE=4G
   QLEVER_CACHE_MAX_SIZE_SINGLE_ENTRY=1G
   # QLEVER_CACHE_MAX_NUM_ENTRIES=10000
   # Database connections of one process: kept open, opened beyond that under load, and the
   # seconds a request waits for one before 503 LAE-OPS-015. api, crdt-ws and scheduler have a
   # pool each: 3 x (10 + 15) = 75, plus about 5 of the sync worker, rebuilds and the CLI, under
   # PostgreSQL's max_connections (100 by default, 3 of them reserved). Raise max_connections
   # before you raise these or run more api processes.
   # LAE_DB_POOL_SIZE=10
   # LAE_DB_MAX_OVERFLOW=15
   # LAE_DB_POOL_TIMEOUT=10
   # Optional: the sync worker's Prometheus GET /metrics (outbox_pending, outbox_failed,
   # sync_lag_seconds, ...) on 127.0.0.1:<port>; unset means no listener. Alert on
   # outbox_failed > 0 (see "Dead letters in the sync queue" below).
   # LAE_SYNC_METRICS_PORT=9100
   LAE_BASE_URI=https://<your host>/id/
   # Language of the derived record label (_label) and of entity_labels.default_label: one of the
   # 57 primary language tags of the AAT language table (en, fr, de, ...; default en). Give every
   # process the same value (api and crdt-ws above all). To change it, follow "Changing the label
   # language" below: restart api and crdt-ws together, then run `lae relabel` (ADR-0036,
   # ADR-0038). Open drafts follow at their next read.
   # LAE_LABEL_LANGUAGE=en
   # Where `lae vocab import` and the Vocabulary Manager's writes (api) put the Value Set policy
   # as SHACL (ADR-0040, ADR-0042); default profiles/shapes/_generated_vocab.ttl in the checkout.
   # The api user must be able to write it.
   # LAE_VOCAB_SHAPES_FILE=/var/lib/lae/_generated_vocab.ttl
   # Sidecar datasets (AAT, ULAN, TGN, Wikidata subset, GeoNames; Step 2.14, ADR-0057): raw
   # downloads, uploads, and each loaded version's N-Quads, which `lae bootstrap export-nt`
   # copies into a rebuilt index. Default deploy/data/sidecars in the checkout; the api user must
   # be able to write it, and "Load a version" only reads server paths inside it.
   # LAE_SIDECAR_DIR=/var/lib/lae/sidecars
   # Required in production: signs the session cookie (shared by api and crdt-ws).
   LAE_SESSION_SECRET=<output of: openssl rand -hex 32>
   # Required in production: shared secret of the internal RPC between api (and scheduler)
   # and crdt-ws.
   LAE_INTERNAL_TOKEN=<output of: openssl rand -hex 32>
   # Where crdt-ws listens, and where api reaches it. Proxy /ws/ to it; never expose /internal/.
   # Run exactly one crdt-ws per database: a second one refuses to start (advisory lock).
   LAE_CRDT_WS_HOST=127.0.0.1
   LAE_CRDT_WS_PORT=8001
   LAE_CRDT_WS_URL=http://127.0.0.1:8001
   # Browser origins that may open a draft room, besides the origin of LAE_BASE_URI. Needed only
   # when the editor is served from another origin than the record URIs (comma-separated).
   # LAE_ALLOWED_ORIGINS=https://editor.<your host>
   # Sites the Resource Introspection Proxy (URL drops and Smart Paste) may or may not fetch
   # (comma-separated host names, which cover their subdomains, or CIDR networks; ADR-0054).
   # Private, loopback, link-local and metadata addresses are always refused. Empty allow list:
   # any other public site. These are the defaults: once a System Admin saves the lists on
   # /admin/settings (system_settings, Step 2.17), the saved values win (as for
   # LAE_DRAFT_TTL_DAYS).
   # LAE_EGRESS_ALLOW=iiif.example.org,media.example.org
   # LAE_EGRESS_DENY=tracker.example.com
   # api's Prometheus GET /metrics (lae_outbox_pending, lae_qlever_delta_triples, lae_rooms_open,
   # lae_http_request_duration_seconds, ...; ADR-0058). With a token the scraper must send
   # `Authorization: Bearer <token>`; without one /metrics answers 404 in production. Do not
   # route /metrics through the reverse proxy either way.
   # LAE_METRICS_TOKEN=<output of: openssl rand -hex 32>
   # Reverse proxies whose X-Forwarded-For the public /sparql endpoint believes for its
   # per-address rate limit (comma-separated addresses or CIDR networks). Unset: the peer
   # address counts, so behind a proxy every client shares one limit.
   # LAE_TRUSTED_PROXIES=127.0.0.1/32
   # Sign-in (docs/dev-setup.md §2); redirect URI https://<your host>/auth/callback.
   LAE_OIDC_ISSUER=https://<your IdP>/realms/<realm>
   LAE_OIDC_CLIENT_ID=<client id>
   LAE_OIDC_CLIENT_SECRET=<client secret>
   # And/or GitHub (docs/dev-setup.md §3); callback URL https://<your host>/auth/callback/github.
   # Without an allowlist any GitHub user can sign in (as Viewer).
   # LAE_GITHUB_CLIENT_ID=<OAuth App client id>
   # LAE_GITHUB_CLIENT_SECRET=<OAuth App client secret>
   # LAE_GITHUB_ALLOWED_ORGS=<organization>
   # LAE_GITHUB_ALLOWED_USERS=<login>,<login>
   # Never set LAE_DEV_USER here: `lae api` refuses to start with it in production.
   ```

   The QLever port must be reachable only from the `lae` hosts (conventions §9). `qlever-server`
   listens on all interfaces and has no bind option, so close the port with a host firewall
   (`ufw`, `nftables`) except for those hosts. It also receives the access token as a
   command-line argument, so local users can see it in the process list; run QLever on a host
   without untrusted local users.

5. Apply the database migrations (repeat after every update, before restarting the units):

   ```sh
   sudo -u lae sh -c 'set -a && . /etc/lae/lae.env && /opt/lae/backend/.venv/bin/lae migrate'
   ```

6. Build the (empty) index once, then install and start the units:

   ```sh
   sudo -u lae sh -c 'cd /var/lib/lae/qlever && set -a && . /etc/lae/lae.env && qlever --qleverfile /opt/lae/deploy/Qleverfile get-data && qlever --qleverfile /opt/lae/deploy/Qleverfile index'
   sudo cp /opt/lae/deploy/systemd/*.service /etc/systemd/system/
   sudo systemctl daemon-reload
   sudo systemctl enable --now qlever lae-api lae-crdt-ws lae-sync-worker lae-scheduler
   ```

   `qlever.service` runs `qlever start --run-in-foreground` and stops on `SIGINT`; with
   `PERSIST_UPDATES = true`, SPARQL updates survive restarts. Its `ExecStart` uses
   `/usr/bin/qlever`; change it if `command -v qlever` says otherwise.

### Settings, maintenance mode and the public SPARQL endpoint

System Admins change the run-time settings on `/admin/settings` (draft lifetime, QLever rebuild
threshold, public SPARQL timeout and rate limit, egress lists, maintenance mode and the notice
for editors); every change is versioned and written to `admin_audit_log`, whose rows the
application cannot update or delete (triggers; the `lae` role still owns the table, ADR-0058). `/admin/health` shows PostgreSQL, QLever (delta triples against the threshold),
the sync queue with its dead letters (Retry, Skip), the open rooms and the scheduler's jobs (Run
now).

**Maintenance mode** (ADR-0058) refuses new record writes: publish, discard, create, clone,
revert, delete, merge, unmerge and batch commit/revert answer 503 `LAE-OPS-001`, `crdt-ws` keeps
editors' changes in their browsers until it ends, and the draft reaper pauses. Reading,
searching, the Public Reader and `/sparql` keep working. It is a gate, not a drain: a write
that started before the switch still commits. Before a restore or a migration that needs a quiet
database, wait until `lae_publish_in_flight` is 0 on every `api` process (`GET /metrics`, or the
dashboard's maintenance panel); it counts every record-writing request past the gate (publish,
batch commit, merge, delete, ...), not publishes alone.

**`/sparql`** is the only public SPARQL endpoint (`GET ?query=` or `POST` form /
`application/sparql-query`): read-only (updates 403, `SERVICE` 403), no authentication,
`sparql_public_timeout_s` and `sparql_public_rate_limit` per client address (an IPv6 client is
its `/64`). Route `/sparql` to `api` in the reverse proxy; never route QLever's port or
`/metrics`. Set `LAE_TRUSTED_PROXIES` to the proxy's address so the rate limit counts clients,
not the proxy. `sparql_public_timeout_s` cannot lengthen a query beyond QLever's own
`default-query-timeout` (`TIMEOUT` in `deploy/Qleverfile`): QLever refuses a longer one from a
caller without the access token, and the proxy then lets QLever's limit apply. As a second line
behind the `SERVICE` check, do not let the QLever host open connections to addresses it has no
reason to reach.

`/health/ready` answers 503 only when PostgreSQL or QLever cannot answer within 2 s; a lagging
sync queue or an open dead letter makes it `"status": "degraded"` with 200, so a load balancer
keeps the `api` in rotation while the dashboard and the `outbox_failed` alert tell the operator.
`labels: "stale"` changes neither: see "Recomputing the stored labels".

### Blue/green rebuilds

QLever's update delta grows with every publish; a rebuild builds a fresh index from PostgreSQL
next to the running one and switches to it in one transaction (Step 2.18, ADR-0059, contract
`docs/contracts/2.18-qlever-blue-green.md`). Publishing and searching continue throughout.

**Settings** (in `/etc/lae/lae.env`, for `api`, `lae-sync-worker` and `lae-scheduler`):

| Setting | Meaning |
| :-- | :-- |
| `LAE_QLEVER_DATA_DIR` | parent of the index directories a rebuild creates (`<dir>/r<UTC stamp>`); a rebuild only ever removes such directories inside it. Give it room for three indexes (current, previous, new). |
| `LAE_QLEVER_REBUILD_PORTS` | two ports, e.g. `7011,7012`; a new index takes the one the active index does not use. Choose two ports other than `LAE_QLEVER_URL`'s (a port something else holds fails the rebuild with `LAE-QLEVER-003`). |
| `LAE_QLEVER_REBUILD_HOST` | host part of the new index's URL (default `localhost`); new indexes run on the scheduler's host |
| `LAE_QLEVER_REBUILD_DISK_FACTOR` | a rebuild starts only with this many times the current index's size free (default 2) |
| `LAE_QLEVER_REBUILD_EXPORT_WORKERS` | worker processes of a rebuild's export (default half the CPUs, at least 1). Fewer leave more of the host to the live index and make the export longer. `lae bootstrap export-nt` keeps its own `--workers` (default one per CPU) |
| `QLEVER_NUM_THREADS`, `QLEVER_MEMORY_FOR_QUERIES`, ... | the sizes of the new server ("Sizing QLever"): the same values as for `qlever.service` |
| `LAE_QLEVER_ACCESS_TOKEN` | as today; every index a rebuild starts uses it |

Without the first two (or without `qlever` and `qlever-index` on the scheduler's `PATH`) rebuilds
are not configured: the dashboard says what is missing and the endpoints answer 503
`LAE-QLEVER-002`. **Firewall:** open both rebuild ports to the `api`, `lae-sync-worker` and
`lae-scheduler` hosts exactly as `LAE_QLEVER_URL`'s port is today, and never to the public.

**When a rebuild runs.** The scheduler job `rebuild_if_needed` (every 10 minutes) requests one
when `qlever_delta_triples` exceeds the `qlever_rebuild_threshold` setting, unless one is running,
the previous index still serves, or the last one failed less than 6 hours ago; nothing rebuilds
because editors are idle. A System Admin can request one on `/admin/health` (Run now on the
QLever panel; the next job run carries it out), or run `lae qlever rebuild [--reason R]` on the
scheduler's host (it runs in the foreground to the swap). One rebuild runs at a time.

**What happens.** Export of published records and live sidecar graphs at a settled outbox
watermark; `qlever index` in a new directory (log in `<dir>/qlever-index-command-output.txt`);
start on the free rebuild port; checks (a triple count, the search triples and their version, an
update the server must acknowledge); replay of the events published since the export; then the swap. Until the swap
nothing the live system reads changes, and a failure leaves the current index live and removes
the new one. Sidecar loads and unloads are refused (409 `LAE-SIDECAR-015`) while a rebuild runs.
After the swap the sync worker, search, backlinks, delete protection and `/sparql` use the
new index within a second.

**Load on the host.** The export workers and `qlever index` run at a CPU priority 10 `nice` levels
below the process that runs the rebuild; the server that is started afterwards does not. This works
the same on macOS and Linux (`os.nice`, `nice -n 10`) and needs no privilege, but it lowers neither
disk use nor PostgreSQL's own work for the export. On Linux, when `sysctl
kernel.sched_autogroup_enabled` is `1` (usual on Debian and Ubuntu), a nice value counts only
against processes of the same session, so it does not put a rebuild behind `qlever.service`; set
`kernel.sched_autogroup_enabled = 0` in `/etc/sysctl.d/` on the host if you want that (not yet tried
on a Linux host). The number of export workers helps either way.

**Status.** `lae qlever status` (or `--json`) and the dashboard's QLever panel show the active
and previous index (generation, URL, port, name, `built_through`), the current or last rebuild
with its phase and error, and the stop command of every server a rebuild manages. The audit log
has one `qlever.rebuild` entry per rebuild with the tail of the index build's output.

**Rollback.** Until the previous index is stopped (at the first job run 10 minutes after the
swap, so 10 to 20 minutes), `lae qlever rollback` or Roll back on the dashboard makes it active
again; publishes made on the new index are replayed into it by the sync worker. It is refused
(409 `LAE-QLEVER-014`) once the previous server is stopped or not answering, or after a sidecar
load or unload. Search works on the previous index only if that index holds the search triples of the
running code; otherwise it answers 503 `LAE-SEARCH-007` until the next rebuild, and
`lae qlever rollback` says so before it acts ("Search and the index" below).

**Sidecar datasets and the index.** `lae sidecar load` and "Load a version" write the dataset's
triples to the active index as updates. That suits samples and monthly changes. For a full
vocabulary (ULAN and TGN have hundreds of millions of triples) load into PostgreSQL only, then
rebuild:

```sh
uv run lae sidecar load tgn tgn.jsonl.gz --version 2026-12 --workers 8 --no-graph
uv run lae qlever rebuild --reason "TGN 2026-12"
uv run lae vocab refresh-membership
```

- `--no-graph` sends QLever nothing, whether or not a rebuild has run and whether QLever runs or
  not. **Unsetting `LAE_QLEVER_URL` does not do this**: after the first rebuild the active index is
  the one in `sync_state.qlever_active`. Do not edit that row.
- The entities are in autocomplete at once (their names are in PostgreSQL). Until the rebuild the
  index holds the dataset's previous version, or nothing of it: SPARQL, the gazetteer's
  coordinates and Value Set rules that follow `broader` do not see the new one. The load says so,
  its manifest has `graph_built: false`, `lae sidecar list` shows `in_index: false`, and
  `/admin/sidecars` says "Not in the search index yet".
- **Nothing requests the rebuild.** The threshold counts the index's update triples, and such a
  load adds none; `lae qlever audit` compares records only and does not report it.
- The rebuild reads `<LAE_SIDECAR_DIR>/<id>/<version>.nq.gz`: keep that file, on the host that
  runs the rebuild. If it is missing, the index gets the entities' types and labels only.
- A rule Value Set keeps its members during such a load and gains those PostgreSQL knows of;
  `lae vocab refresh-membership` after the rebuild computes them exactly.
- A live version cannot be loaded again under its name (`LAE-SIDECAR-005`). To put it into the
  index without a rebuild, load the file under another version name without `--no-graph`.
- The admin page has no such option: use the command.

**Abandon.** `lae qlever abandon` gives up a rebuild before its swap: the new server is stopped
and its files removed; the current index is untouched.

**The legacy index.** The index you started yourself (`qlever.service`, `make up`) has
generation 0 and is never stopped and never removed by a rebuild. After the first swap it keeps
running unused; `lae qlever status` prints the command to stop it, by its name and port. From
then on the active index is in `sync_state.qlever_active` and `LAE_QLEVER_URL` is only the
fallback before any rebuild. Servers a rebuild started are stopped only by name and port
(`qlever stop --name <name> --cmdline-regex '^\S*qlever-server -i <name> .*-p <port> '`); never
run a bare `qlever stop`, which stops every QLever on the machine. The new index is started
detached, not by systemd: if it stops answering, the next job run starts it again from its
directory. `make down` stops a rebuild's servers on `LAE_QLEVER_REBUILD_PORTS` by their name
(`lae-r<UTC stamp>`) and port, and no other server on those ports.

**Restarting `lae-scheduler` under systemd.** The new index is a child of the scheduler, so it
is in the control group of `lae-scheduler.service`, and systemd's default
(`KillMode=control-group`) stops it together with the scheduler: after a rebuild has swapped,
`systemctl restart lae-scheduler` (every deploy) also stops the active QLever. Nothing is lost
(its updates are on disk; the sync worker waits), and the next `rebuild_if_needed` run starts it
again, but until then (up to 10 minutes, plus the time the index takes to load) search
and delete checks fail and `/health/ready` reports `qlever`. This has not been
tried on a systemd host. Until it is settled (`docs/questions.md`, Step 2.18 item 17), either
add `KillMode=process` to the unit with a drop-in (systemd then stops only the scheduler itself;
the scheduler ends the `qlever index` it started, but any other child is left to finish), or
plan for that outage at each restart of the unit.

**What to alert on:**

| Signal | Where | Meaning |
| :-- | :-- | :-- |
| a `qlever.rebuild` audit entry with phase `failed`, or `qlever_rebuild_failed` in the scheduler log | dashboard, `journalctl -u lae-scheduler` | the rebuild stopped with the code shown; the current index is untouched. The threshold tries again after 6 hours; fix the cause (disk, port, a sidecar load) or request one by hand |
| a rebuild in the same phase for hours | `lae qlever status` | a large build, or a replay that cannot reach the new server (`LAE-QLEVER-008` after an hour) |
| `qlever_active_restarted` in the scheduler log | `journalctl -u lae-scheduler` | the active index had stopped and was started again |
| `/health/ready` `qlever` `error` | `/health/ready`, dashboard | the active index does not answer |
| `sync_target_generation` differs from the generation in `lae qlever status` for more than a minute | the sync worker's `/metrics` | the worker has not switched; check its log |
| `lae qlever audit` exits 1, or a `qlever.audit` audit entry | nightly job at 04:00, `admin_audit_log` | a sampled record differs between PostgreSQL and the index; `lae qlever audit --repair` queues each record that differs for the sync worker again and lists under `needs_rebuild` those only a rebuild repairs (above all bulk-loaded records nobody has edited, which have no stored revision). If a large part of the sample differs, rebuild instead |

### Search and the index

Search reads triples made for it, which every rebuild and the sync worker write into the index
(ADR-0074). The index says which version of them it holds. If that is not the version of the running
code, `/api/search`, the search page and a Grid selection made from a search answer 503
`LAE-SEARCH-007` ("Search is being prepared") until a rebuild has swapped. Everything else works:
editing, publishing, autocomplete, backlinks, delete checks and `/sparql`. A new installation needs
nothing: its first index has them.

**Upgrading an installation whose index was built before this version** (the release that brings
faceted search on search triples, #305), and later any release whose notes say that the search
triples changed:

*With search available throughout.*

1. Stop `lae-sync-worker` and `lae-scheduler`. Leave `api` and `crdt-ws` running the old code. Publishes
   now wait in the outbox. Deletes are refused as soon as more than 5,000 records wait (ADR-0044), so
   do not combine this with a bulk load.
2. Install the new code beside the old one and run `lae qlever rebuild` with it. It exports, builds,
   checks, replays what was published meanwhile, and swaps.
3. Right after the swap restart every process with the new code (`api`, `crdt-ws`, `lae-sync-worker`,
   `lae-scheduler`). Only between the swap and the restart does the old search find no words: a
   search with words answers "0 records", not an error; browsing by class still works. **Never start
   the old code's sync worker against the new index**: it would write the records without their search
   triples (`lae qlever audit` finds such records, `--repair` heals them).

Rehearsed on 4,288 records with the previous release (2026-12-24): what was published while the worker
was stopped is in the new index and is found by its new words after the restart; the audit of every
record found no difference.

*The simple way.* Deploy, restart everything, run `lae qlever rebuild`. Search answers
`LAE-SEARCH-007` until the swap: measured 33 and 43 minutes for a rebuild
of 5.3M records on the development Mac (`docs/perf/search-flattened.md`).

**Rolling back.** Going back to the previous index (`lae qlever rollback`, possible for 10 to 20 minutes after the
swap), or to the old code after an index without a text index is live, leaves search without results
or unavailable until another rebuild with the code that runs. Nothing is lost, and all other functions
work.

### Changing the label language

`LAE_LABEL_LANGUAGE` is read once, when a process starts. To change it:

1. Set `LAE_LABEL_LANGUAGE` in the environment of every process (`/etc/lae/lae.env`).
2. Optional: see what would change. A dry run writes nothing, takes no lock, and may run at any
   time:

   ```sh
   sudo -u lae sh -c 'set -a && . /etc/lae/lae.env && /opt/lae/backend/.venv/bin/lae relabel --dry-run --report /tmp/relabel-dry-run.jsonl'
   ```

3. Restart `api` and `crdt-ws` together: `sudo systemctl restart lae-api lae-crdt-ws`.
4. **After** the restart, recompute the stored labels under the new value (a process still running
   with the old value would write old-language labels behind it): `lae relabel`, as in the next
   section. The files of the sidecar datasets are read again, because the default label of an
   AAT, ULAN or TGN entity depends on names the database does not hold.
5. No second restart and no QLever rebuild.

`lae relabel` has no language option: it relabels under the value the installation is configured
with. Switching back and running it again restores the previous default labels. The Public Reader
title follows the setting by itself. **Published records keep their stored `_label`** (in the raw
JSON-LD, the revisions, and `rdfs:label` in QLever) until they are next published.

### Recomputing the stored labels

`entity_labels` holds the name each entity is shown by, for each language. Publishing and loading
keep it right. It has to be computed again when the rule changes (an upgrade says so), when
`LAE_LABEL_LANGUAGE` changes, and when a concept of yours is published that states another language,
or Primary Name, as its `equivalent`. Run the commands as the other `lae` commands, with the
environment of `/etc/lae/lae.env`:

```sh
sudo -u lae sh -c 'set -a && . /etc/lae/lae.env && /opt/lae/backend/.venv/bin/lae relabel'
```

| Command | What it does |
| :-- | :-- |
| `lae relabel` | computes every row and writes those that differ |
| `lae relabel --dry-run [--report FILE]` | writes nothing and says what would change; with a report, one JSON line for each row |
| `lae relabel --since TIME` | only the records published since `TIME` (and 10 minutes before) |
| `lae relabel --if-stale` | nothing, if the last complete run used the same code, language and concepts |
| `lae relabel --check [--sample N]` | writes nothing and compares all rows, or `N` at random, with what this code would write; lists the first 20 differences |

- **Users keep working.** It writes in transactions of at most 500 rows (`--batch`) and waits for
  nobody; a publish of a record in the same batch waits some milliseconds and wins. It changes only
  the two label columns of `entity_labels`: no record, no revision, nothing in QLever or in
  autocomplete.
- **It may be interrupted** (Ctrl-C, a restart) at any time. Run it again: it passes over what is
  right, and a run that finds nothing to do changes no row.
- **Exit code 1** means that something is left undone or differs; stderr says what. Rows that other
  transactions held: run it again. Not during `lae bootstrap load`, `lae bootstrap rewrite-refs`
  or another `lae relabel`: it refuses.
- **Sidecar datasets** are read from the file they were loaded from (`sidecar_datasets.manifest`, key
  `source`). Keep those files. If one is gone, cannot be read to its end, or is not the file that was
  loaded, that dataset's other rows stay as they are, the rest is done, and the command exits 1
  and names the file. Put it back, or load the dataset again (`lae sidecar load`), then run
  `lae relabel` again. Rows that an earlier version left and the present file does not have
  (`not_in_file`) stay as they are; load with `--prune` to be rid of them.
- `GET /health/ready` shows `labels: "stale"` until a complete run matches the code, the setting and
  the concepts. That does not make it fail. A new installation shows it until its first run.
  The daily job `labels_refresh` (03:30 UTC) runs `--if-stale`, so a changed language concept
  reaches older records within a day.

**Upgrading a database that has data** (the release with migration `0021`; contract 1.19c §5.2):

1. Check that the files of the sidecar datasets are there:
   `psql -d lae -c "SELECT id, manifest ->> 'source' FROM sidecar_datasets WHERE graph_iri IS NOT NULL"`.
2. With the new code installed and the old processes still running: `lae migrate`.
3. `lae relabel`. Note the `started_at` it prints. Do not load a sidecar dataset or records with the old
   code from here to step 4.
4. Restart `api`, `crdt-ws`, `sync-worker` and `scheduler` together.
5. `lae relabel --since <started_at>`, for what the old processes published meanwhile.
6. `lae relabel --check --sample 100000`. Expect exit code 0.

Step 3 takes 12 to 16 minutes for 5.3M records with AAT, ULAN and TGN, and 19 to 26 for 10M; step 6
about one minute; a check of everything 6 to 9 and 10 to 13. These are extrapolated from a run on 0.9M
records and all three datasets (contract 1.19c §5.2 says how). Expect 10 to 15 GB of write-ahead log for 5.3M records. Until
step 4 people see what they saw before, except that a record may already show its better name. Going back
to the old version is safe: it reads the new rows. But what it publishes it writes by the old rule,
and nothing reports that: `sync_state.labels` still names the new one, so `labels` is not `stale`
and `--if-stale` does nothing. After going back, do steps 3 to 6 again when you install the new
version again (a plain `lae relabel`, not `--if-stale`). The same holds if step 5 is left out: only a
check of all rows finds the few records published between steps 3 and 4. Afterwards `VACUUM (ANALYZE) entity_labels`
is useful, not necessary: autovacuum does the same.

### Names index of autocomplete

Suggestions come from three PostgreSQL tables (`autocomplete_entities`, `autocomplete_names`,
`autocomplete_words`; ADR-0073), not from QLever: they work while QLever is down or being rebuilt.
Every publish, load, delete and merge keeps them right by itself. There is a command for the rest;
run it as the other `lae` commands, with the environment of `/etc/lae/lae.env`:

| Command | What it does |
| :-- | :-- |
| `lae autocomplete status` | state, how many entities are indexed, pending or missing, indexes, sizes |
| `lae autocomplete build` | adds what is missing. Suggestions keep working, except when there is so much to do that it rebuilds the indexes (100,000 or more entities, and as many as there are already); it then says so |
| `lae autocomplete build --rebuild-indexes` | the fast way for a large sidecar load; suggestions answer 503 `LAE-SEARCH-005` until it ends |
| `lae autocomplete build --full` | empties the tables first; needed, and done by itself, after an upgrade that changes the folding rules (`FOLD_VERSION`) |
| `lae autocomplete audit [--all] [--repair]` | compares the tables with the records and labels (10,000 at random, or all) |
| `lae autocomplete repair --since TIME` | writes the names of every record published since `TIME` again |

Each prints JSON (`status` with `--json`) and exits 1 when something is left undone. Publishing goes
on during all of them. A build that was interrupted is run again; it continues. A rebuild waits for
transactions that were open when it creates an index, so do not run it next to `pg_dump` or
another long transaction.

**Size.** With 5.3M records and AAT, ULAN and TGN in full (8.8M entities), the tables and their
indexes take 20.5 GB, and `build` from nothing took 8 minutes on the development Mac
(`docs/perf/autocomplete-postgres.md`).

**PostgreSQL settings.** A search of several words sets `work_mem` to 64 MB for its own
transaction, and one `api` process runs at most 8 searches at a time: at worst 512 MB for each `api`
process, in the PostgreSQL server; usually a few MB. Give `shared_buffers` at least the 5 GB of
`autocomplete_names` and its indexes: with the stock 128 MB a search such as `joh b` reads tens of
thousands of pages from the system's cache each time and takes four times as long (340 instead of
80 ms, `docs/perf/autocomplete-postgres.md` §3).

**Upgrading a database that has data** (the release with migration `0020`):

1. `lae migrate` (instant).
2. `lae autocomplete build`, while the old processes still serve. Note the `started_at` it prints
   (if it has to be run again, it continues and prints the same time; a later build of a finished
   index prints a new one, which is too late for step 4).
   For each sidecar dataset it reads the file the dataset was loaded from again
   (`sidecar_datasets.manifest`, key `source`), because the database has one label per language
   only. If the file is gone, those entities are found by their labels only, without years or
   parents, and the command exits 1. Put the file back and run `lae autocomplete build --full`.
3. Restart every process with the new code.
4. `lae autocomplete repair --since <started_at>`, for what the old processes published meanwhile.

Stopping all processes first, then steps 1, 2 and 3, is as good and needs no step 4.

**Jobs** of `lae scheduler`: `autocomplete_index` (every 10 minutes, at most 5) indexes what a large
sidecar load left; `autocomplete_audit` (daily, 04:30 UTC) adds what is missing and checks 10,000
entities. It logs the error `autocomplete_audit_failed` when something differs: run `lae
autocomplete audit --all --repair`.

## Backups (pgBackRest)

PostgreSQL holds everything that cannot be rebuilt; QLever is rebuilt from it. pgBackRest
archives every WAL segment and takes base backups, so the database can be restored to any moment
the retention covers (point-in-time recovery, PITR). Files outside the database are not in these
backups: `LAE_SIDECAR_DIR`, `LAE_VOCAB_SHAPES_FILE` and `/etc/lae/lae.env` belong in the host's
file backups. With `LAE_BACKUP_STANZA` set, `lae scheduler` runs (UTC; ADR-0063):

| Job (`/admin/health`) | When | What |
| :-- | :-- | :-- |
| `backup_full` | Sunday 01:00 | `pgbackrest backup --type=full` |
| `backup_incremental` | daily 02:00 | `pgbackrest backup --type=incr` |
| `backup_verify` | Sunday 05:00 | restores the newest backup into a scratch cluster and checks it |

A System Admin (`manage_backups`) starts a backup (full, differential or incremental) or a check
with a reason on `/admin/backups`, which lists every run with its log; `POST
/api/admin/backups` and `POST /api/admin/backups/verify` are audited in `admin_audit_log`. From
the shell (as `lae`, with `/etc/lae/lae.env` loaded):

```sh
lae backup run --type full --reason "before the upgrade"   # incr (default), diff or full
lae backup verify --reason "after moving the repository"
lae backup list --limit 20                                 # JSON, newest first
```

They exit 0 on success, 1 when the run failed (its row says why), 2 when `LAE_BACKUP_STANZA` is
unset and 4 when another run holds the backup lock. One run at a time per database (an advisory
lock): the API answers 409 `LAE-OPS-012` while one runs, and a scheduled run waits for up to four
hours. **Maintenance mode does not stop backups or checks**: they write no record, and a backup
is what you take before maintenance work.

Each run is one `backup_jobs` row: `queued` → `running` → `succeeded` or `failed`, with
`details.error` naming the failure (`backup_failed`, `timeout`, `pgbackrest_missing`,
`restore_failed`, `schema_mismatch`, `port_in_use`, `cleanup_incomplete`, `interrupted`, ...).
A backup records its label, type, `location` (`repo1:<stanza>/<label>`), sizes, WAL range, and
the database's `records` count and schema revision; its `checksum` is `sha256:` of the backup's
`backup.manifest` (read with `pgbackrest repo-get`), which lists every file of the backup with
the file's own checksum, so it identifies the backup and changes if any file of it does. The
`log` is pgBackRest's console output, the first 16 KiB and the last 48 KiB of it, with the
cipher passphrase, S3 keys and database passwords replaced by `[REDACTED]`.

**The check (`verify`)** takes the newest backup without an error, creates a scratch cluster in
`LAE_BACKUP_SCRATCH_DIR` (`initdb` for its configuration, `pgbackrest restore --type=immediate`
into it), starts it on `LAE_BACKUP_VERIFY_PORT` (Unix socket only, no archiving), and reads
`SELECT COUNT(*) FROM records`, the `alembic_version` and the columns. It fails when the
revision is not `alembic heads` of the running code or a table or column of the models is
missing; a count that differs from the one the backup's run recorded is reported
(`records_match`), not failed, because writes during the backup move it. It refuses to start
when the port is in use, and it always stops the cluster (`pg_ctl stop -m immediate`) and
removes its directory, after a failure, a timeout or a shutdown too (`details.cleanup`); a
directory left by a killed process is removed by the next check. It needs free space for a full
restore of the database there.

### Install pgBackRest

pgBackRest 2.36 or later (backups are found by their annotation):

```sh
brew install pgbackrest                       # macOS (Homebrew)
sudo apt install -y pgbackrest                # Debian/Ubuntu, from the PGDG repository above
pgbackrest version
```

### Configure (production, Debian/Ubuntu)

pgBackRest runs as `postgres`, like the server. `lae` runs the backups through `sudo` and the
check's restore as itself, as a member of the `postgres` group (to read the repository and the
configuration).

1. The repository, the log directory and the configuration (`deploy/pgbackrest/pgbackrest.conf`:
   a local repository in `/var/lib/pgbackrest`, four weekly full backups kept, S3 as a commented
   alternative). Set `pg1-path` to `SHOW data_directory;` of the server.

   ```sh
   sudo install -d -o postgres -g postgres -m 0750 /var/lib/pgbackrest /var/log/pgbackrest /etc/pgbackrest/conf.d
   sudo install -o postgres -g postgres -m 0640 /opt/lae/deploy/pgbackrest/pgbackrest.conf /etc/pgbackrest/pgbackrest.conf
   ```

   To encrypt the repository (required on S3), uncomment `repo1-cipher-type` and give the
   passphrase (and any S3 keys) a file of their own, before step 3. Keep a copy of the
   passphrase away from this host: without it no backup can be restored.

   ```sh
   printf '[global]\nrepo1-cipher-pass=%s\n' "$(openssl rand -base64 48)" | sudo install -o postgres -g postgres -m 0640 /dev/stdin /etc/pgbackrest/conf.d/secrets.conf
   ```

2. WAL archiving (`deploy/pgbackrest/postgresql-archive.conf`); `archive_mode` needs a restart:

   ```sh
   sudo install -o postgres -g postgres -m 0644 /opt/lae/deploy/pgbackrest/postgresql-archive.conf /etc/postgresql/16/main/conf.d/lae-archive.conf
   sudo systemctl restart postgresql
   ```

3. Create the stanza and check that WAL reaches the repository:

   ```sh
   sudo -u postgres pgbackrest --stanza=lae stanza-create
   sudo -u postgres pgbackrest --stanza=lae check
   ```

4. Let `lae` run pgBackRest as `postgres` (exactly that program, stanza first), read the
   repository, and keep its scratch clusters in `/var/lib/lae/verify`. The units' default
   `NoNewPrivileges=true` forbids `sudo`, so `lae-api` and `lae-scheduler` get the drop-in
   `deploy/systemd/lae-backups.conf` (which sets only `NoNewPrivileges=false`):

   ```sh
   sudo usermod -aG postgres lae
   echo 'lae ALL=(postgres) NOPASSWD: /usr/bin/pgbackrest --stanza=lae *' | sudo install -m 0440 /dev/stdin /etc/sudoers.d/lae-pgbackrest
   sudo visudo -cf /etc/sudoers.d/lae-pgbackrest
   sudo install -d -o lae -g lae -m 0700 /var/lib/lae/verify
   for unit in lae-api lae-scheduler; do sudo install -D -m 0644 /opt/lae/deploy/systemd/lae-backups.conf /etc/systemd/system/$unit.service.d/backups.conf; done
   sudo systemctl daemon-reload
   ```

5. Add to `/etc/lae/lae.env`, restart `lae-api` and `lae-scheduler`, then take the first full
   backup and check it:

   ```sh
   LAE_BACKUP_STANZA=lae
   LAE_BACKUP_COMMAND=sudo -n -u postgres /usr/bin/pgbackrest
   # The check's restore runs as lae, into its own scratch cluster.
   LAE_BACKUP_RESTORE_COMMAND=/usr/bin/pgbackrest
   # initdb and pg_ctl of the server's major version, for the scratch cluster.
   LAE_BACKUP_PG_BIN_DIR=/usr/lib/postgresql/16/bin
   LAE_BACKUP_SCRATCH_DIR=/var/lib/lae/verify
   # Defaults: pgBackRest's own configuration file, port 5499, 6 h per backup, 3 h per restore.
   # LAE_BACKUP_CONFIG=/etc/pgbackrest/pgbackrest.conf
   # LAE_BACKUP_VERIFY_PORT=5499
   # LAE_BACKUP_TIMEOUT_SECONDS=21600
   # LAE_BACKUP_VERIFY_TIMEOUT_SECONDS=10800
   ```

   ```sh
   sudo systemctl restart lae-api lae-scheduler
   sudo -u lae sh -c 'set -a && . /etc/lae/lae.env && /opt/lae/backend/.venv/bin/lae backup run --type full --reason "first full backup"'
   sudo -u lae sh -c 'set -a && . /etc/lae/lae.env && /opt/lae/backend/.venv/bin/lae backup verify --reason "first check"'
   ```

On macOS (Homebrew or Postgres.app) the server runs as your login, so no `sudo` is needed:
install the configuration as `$(brew --prefix)/etc/pgbackrest/pgbackrest.conf` with the
`pg1-path` and `pg1-socket-path` noted in it, add the archiving settings to the server's
`postgresql.conf`, and leave `LAE_BACKUP_COMMAND` at its default `pgbackrest`.

### Point-in-time recovery

**Rehearse it** on a laptop with pgBackRest installed: one local-only test does the whole
drill in throwaway clusters under `/tmp` (it never touches a running server): a full backup with
`lae`'s backup job, the check, then a row written, the time noted, the row deleted, a restore to
the noted time into a second cluster, and the row is back. Both clusters are stopped and removed
afterwards. Give it a free port:

```sh
cd backend
LAE_TEST_PGBACKREST_PORT=5455 uv run pytest -rs tests/backup/test_pgbackrest_real.py
```

**Restore part of the data** (a record deleted or overwritten by mistake) into a copy next to
the live server, never over it. Find the moment before the mistake (the record's history, the
audit log) and restore to it on a spare port:

```sh
TARGET='2026-12-04 10:15:00+00'     # just before the mistake
COPY=/var/lib/postgresql/pitr
sudo install -d -o postgres -g postgres -m 0700 "$COPY"
sudo -u postgres pgbackrest --stanza=lae --pg1-path="$COPY" --type=time --target="$TARGET" --target-action=promote --archive-mode=off restore
# Debian keeps the configuration in /etc: give the copy minimal files of its own.
sudo -u postgres sh -c "touch '$COPY/postgresql.conf' '$COPY/pg_ident.conf' && echo 'local all all peer' > '$COPY/pg_hba.conf'"
sudo -u postgres /usr/lib/postgresql/16/bin/pg_ctl -D "$COPY" -l "$COPY.log" -w -o "-c port=5456 -c listen_addresses='' -c archive_mode=off" start
sudo -u postgres psql -p 5456 -d lae -c "SELECT uri, version, status FROM records WHERE uri = '<the record>'"
```

Take what you need from the copy (`pg_dump -p 5456 --data-only --table=...`, or the record's
JSON from `records.data` re-imported with `lae import jsonld`), then stop and remove it:

```sh
sudo -u postgres /usr/lib/postgresql/16/bin/pg_ctl -D "$COPY" -m fast -w stop
sudo rm -rf "$COPY" "$COPY.log"
```

**Restore the whole database** (the server or its disk is lost): stop every `lae` unit, stop
PostgreSQL, restore in place (`--delta` reuses the files that are still right), start it, and
rebuild the QLever index from PostgreSQL (`lae bootstrap export-nt` and `build-index` as above,
or the blue/green rebuild); the sync queue's watermark belongs to the old index.

```sh
sudo systemctl stop lae-api lae-crdt-ws lae-sync-worker lae-scheduler
sudo systemctl stop postgresql
sudo -u postgres pgbackrest --stanza=lae --delta restore                              # the latest moment
# or: sudo -u postgres pgbackrest --stanza=lae --delta --type=time --target="$TARGET" --target-action=promote restore
sudo systemctl start postgresql
```

### Preservation export (LOUD)

`lae export loud --out <dir>` writes every published record (`status = 'active'`,
`version >= 1`; drafts and never-published records are not exported) for a preservation
download, from one consistent snapshot of the database:

| File | Contents |
| :-- | :-- |
| `records.jsonl.gz` | one JSON-LD document per line, as `/id/{uuid}` serves it: embedded nodes have no `id` (internal `/node/` IRIs stripped), no transcluded labels |
| `records.nt.gz` | the same documents as N-Triples; embedded nodes are blank nodes `_:r<record uuid>b<n>` |
| `tombstones.jsonl.gz` | records published once and now deleted or merged: `{"id", "status", "merged_into"}`, without data |
| `manifest.json` | counts, SHA-256 and size of each file, snapshot time, schema revision, expander and context versions, records that could not be written as RDF |

It runs on a live database, streams in batches (`--batch`, default 500) across `--workers`
processes (default: CPUs; `0` runs in one process), and is deterministic: the same data gives
the same three data files byte for byte. Files are written as `*.partial` and renamed when
complete. Exit 0, or 1 when some records could not be written as N-Triples (they are in the
JSON-LD file and listed in the manifest).

```sh
sudo -u lae sh -c 'set -a && . /etc/lae/lae.env && /opt/lae/backend/.venv/bin/lae export loud --out /var/lib/lae/exports/2026-12-04'
```

## Dead letters in the sync queue

`sync-worker` applies the outbox to QLever. An event it cannot apply becomes a **dead letter**:
its row in `outbox_events` gets `status = 'failed'` and the cause in `last_error`, and the worker
goes on with the next event. This happens on the live path (an event QLever rejects five times,
each rejection confirmed by a probe update that QLever accepts and a second send it rejects
again, or an event that cannot be translated five times) and in catch-up (a `done` event above a lowered watermark,
after an index rebuild or restore, that QLever now rejects or whose stored revision cannot be
read; `last_error` then has `"catch_up": true`). Only the record of that event falls behind in
QLever; every other record stays current. If QLever rejects the probe too, the endpoint refuses
every update (a wrong `LAE_QLEVER_UPDATE_URL` answering 404 or 405, a proxy): no event is
blamed, nothing is written, and the worker retries with backoff until it is fixed. Contract:
`docs/contracts/1.11-sync-worker.md` §7 and §8 (ADR-0037, ADR-0039).

What to watch (`GET /metrics` needs `LAE_SYNC_METRICS_PORT`; the listener is up before the first
catch-up starts):

| Signal | Where | Meaning |
| :-- | :-- | :-- |
| `outbox_failed` > 0 | sync worker `GET /metrics` | at least one dead letter (live or catch-up). **This is the alarm:** alert on any value above 0 |
| `sync_catch_up_dead_letters_total`, `sync_dead_letters_total` increase | same | a dead letter was just made (in catch-up; in total) |
| `sync_catch_up_events_total` increases | same | a catch-up is replaying (an index was rebuilt or restored) |
| `sync_unavailable_total` grows, `sync_watermark` does not move | same | QLever is down, or refuses every update |
| log `sync_dead_letter`, level error, with `event_id`, `record_id`, `error` and `during` (`catch_up` or `live`) | worker log | one per dead letter |
| log `sync_updates_refused`, level error, with `status`, `body` (token removed, then the first 2000 characters), `consecutive` and `during` (`live` or `catch_up`) | worker log | the probe update was rejected; retried with backoff; no event is touched |
| log `sync_updates_refused` with `during="live"`; `sync_unavailable_total` and `sync_lag_seconds` grow, `outbox_failed` does not | worker log, `GET /metrics` | the endpoint rejects every update; no event is touched; the worker retries by itself |
| log `sync_caught_up`, level info (warning with a dead letter), with `events` and `dead_letters` | worker log | catch-up finished |
| `outbox_events` rows with `status = 'failed'` | Postgres; `lae sync-worker --failed` | the durable list of dead letters and their causes |

What to do:

1. List them: `lae sync-worker --failed` (from `backend/`, `uv run lae sync-worker --failed`; in
   production `sudo -u lae sh -c 'set -a && . /etc/lae/lae.env && /opt/lae/backend/.venv/bin/lae
   sync-worker --failed'`). It prints one JSON line per dead letter (`id`, `kind`, `record_id`,
   `from_version`, `to_version`, `attempts`, `created_at`, `processed_at`, `last_error`), only
   reads, needs no QLever settings, and can run while the worker runs. Each line names the
   record and the cause.
2. `LAE-SYNC-004` (QLever rejected the update; `body` holds its answer): the record is behind in
   QLever by at least one version. Publish the record again with any edit; its next event
   replaces all its triples. Or wait for the next index rebuild, which reads the current data.
3. `LAE-SYNC-001` or `-002` (a revision is missing or unreadable): the damage is in Postgres
   (`record_revisions`), not in QLever. Restore that row from a backup; until then every later
   event of the record is a dead letter too. A rebuild makes the index right for the record's
   current version in the meantime.
4. `LAE-SYNC-003`: the worker is older than the code that wrote the event. Deploy the matching
   version, then treat as 2.
5. `sync_updates_refused` in the log (live or in catch-up): fix `LAE_QLEVER_URL` /
   `LAE_QLEVER_UPDATE_URL` or the server. The worker recovers by itself and no event is lost.
6. Never set a `failed` row back to `pending` or `done` by hand: an old event sent on its own can
   undo a later one.

## When the sync worker stops

`lae sync-worker` exits with one of these codes, and `deploy/systemd/lae-sync-worker.service`
restarts it only after 1 (contract `docs/contracts/1.11-sync-worker.md` §8.5 and §9, ADR-0039):

| Code | When | The unit |
| :-- | :-- | :-- |
| 0 | stopped by `SIGTERM`/`SIGINT` | not restarted |
| 1 | may pass by itself, or unknown: Postgres unreachable, the connection lost, a database error of unknown kind | restarted every 5 s, without limit (`StartLimitIntervalSec=0`) |
| 2 | refuses to start: `LAE_QLEVER_URL` or `LAE_QLEVER_ACCESS_TOKEN` missing, `LAE_DATABASE_URL` cannot be parsed, the metrics port cannot be bound, or the watermark is not an integer | **not restarted** |
| 4 | a database error that will not pass by itself: SQLSTATE class 42 (our SQL against the wrong schema, a missing privilege), 23 (a violated constraint), 22 (bad data), 0A | **not restarted** |

QLever being down or refusing updates never stops the worker: it retries with backoff.

What to watch:

| Signal | Where | Meaning |
| :-- | :-- | :-- |
| unit `lae-sync-worker` is `failed` with exit status 4; the log has `sync_worker_failed` with `persistent=true`, a `sqlstate` and a traceback; `/metrics` no longer answers | `systemctl status`, `journalctl -u lae-sync-worker` | a database error that will not pass by itself; **the worker stays down until someone starts it** |
| unit `failed` with exit status 2; `refusing to start: …` on stderr | same | a setting is missing or the watermark is not an integer; not restarted |
| unit `failed` with exit status 2; `refusing to start: LAE_DATABASE_URL is not a valid PostgreSQL URL: …` on stderr | same | `LAE_DATABASE_URL` cannot be parsed (no scheme, a port that is not a number, a parameter asyncpg refuses); not restarted |
| unit `failed` with exit status 2; `refusing to start: cannot listen for metrics on <host>:<port>: …` on stderr | same | another process holds `LAE_SYNC_METRICS_PORT`, the port needs a privilege, or `LAE_SYNC_METRICS_HOST` is not an address of this host; not restarted |
| unit restarting every 5 s with exit status 1 and `sync_connection_lost` or `sync_database_unreachable` | same | Postgres is away, its host name does not resolve, or it refuses the connection (a failed login, a TLS certificate that does not verify, a login method the client lacks: read `error`); the worker comes back by itself once it can connect |
| unit restarting every 5 s with exit status 1 and `sync_worker_failed` with `persistent=false` | same | a database error of unknown kind keeps coming back: read the traceback |

**The alarm for a stopped worker** is the unit state (`systemctl is-failed lae-sync-worker`) or
a failed scrape of `/metrics`; alert on either. Nothing is lost while it is down: events stay
`pending` and are sent after the start.

What to do:

1. Exit status 4: read the `sync_worker_failed` line. SQLSTATE class 42 with an undefined table
   or column means the schema and the code do not match: run the migrations or deploy the
   matching version. `42501`: grant the `lae` role the privilege. Class 22 or 23: a row the
   worker reads or writes is wrong; report it as a bug with the traceback. Then
   `sudo systemctl start lae-sync-worker`.
2. Exit status 2: fix `/etc/lae/lae.env` (`LAE_DATABASE_URL`, or `LAE_SYNC_METRICS_PORT` and
   `LAE_SYNC_METRICS_HOST`, or stop the process that holds the port) or the
   `qlever_index_watermark` row of `sync_state`, then `sudo systemctl start lae-sync-worker`.
3. After a migration, or a restore into the live database, check the unit and start it if it is
   `failed`: a worker that met the schema half-way has stopped with 4.
4. Installing the changed unit: `sudo cp /opt/lae/deploy/systemd/lae-sync-worker.service
   /etc/systemd/system/`, `sudo systemctl daemon-reload`,
   `sudo systemctl restart lae-sync-worker`.

`lae sync-worker --replay-after` and `--failed` report a database error the same way and exit
with the same codes; `--replay-after` still prints the last event id it applied.
