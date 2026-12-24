"""Process settings, loaded from ``LAE_*`` environment variables.

This is the only module that reads the environment (conventions §2). Defaults match the native
development setup started by ``make up`` (see the root README and ``deploy/README.md``). Every
field is optional; secrets are ``SecretStr`` so they never appear in ``repr`` or logs.
"""

from __future__ import annotations

import ipaddress
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

from lae.labels.langtags import AAT_LANGUAGE_TAGS, normalize_tag

Environment = Literal["development", "test", "staging", "production"]
LogLevel = Literal["debug", "info", "warning", "error", "critical"]


class Settings(BaseSettings):
    """Settings shared by every ``lae`` process; each field reads ``LAE_<FIELD>``."""

    model_config = SettingsConfigDict(env_prefix="LAE_")

    env: Environment = "development"
    """Deployment environment; ``production`` refuses ``dev_user`` (decision E2, Step 1.7)."""

    database_url: str = "postgresql+asyncpg://localhost:5432/lae"
    """SQLAlchemy async URL of the system-of-record database."""

    db_pool_size: Annotated[int, Field(ge=1)] = 10
    """Database connections one process keeps open (``LAE_DB_POOL_SIZE``; ADR-0071).

    ``api``, ``crdt-ws`` and ``scheduler`` each have such a pool, so together they may open
    ``3 * (db_pool_size + db_max_overflow)`` connections (75 by default) besides the few the sync
    worker, rebuilds and the CLI open themselves; keep that below Postgres's ``max_connections``
    (100 by default) when you raise either value or run several ``api`` processes.
    """

    db_max_overflow: Annotated[int, Field(ge=0)] = 15
    """Connections a process may open beyond ``db_pool_size`` under load (``LAE_DB_MAX_OVERFLOW``);
    they are closed when they are returned."""

    db_pool_timeout: Annotated[float, Field(gt=0)] = 10.0
    """Seconds a request waits for a free connection before it is answered 503 ``LAE-OPS-015``
    (``LAE_DB_POOL_TIMEOUT``)."""

    qlever_url: str | None = None
    """QLever SPARQL query endpoint, e.g. ``http://localhost:7010``; unset means no QLever."""

    qlever_update_url: str | None = None
    """QLever SPARQL Update endpoint (internal only, conventions §9); often equal to the above."""

    qlever_access_token: SecretStr | None = None
    """QLever access token, required by its update endpoint (``deploy/Qleverfile``)."""

    qlever_data_dir: Path | None = None
    """Parent directory of the index directories blue/green rebuilds create (Step 2.18).

    ``lae qlever rebuild`` builds each new index in ``<dir>/r<UTC timestamp>`` and only ever
    empties or removes such directories inside it (``lae.sync.rebuild``).
    """

    qlever_rebuild_ports: Annotated[tuple[int, int] | None, NoDecode] = None
    """The two ports of blue/green rebuilds, ``LAE_QLEVER_REBUILD_PORTS=7011,7012``.

    A new index goes on the one the active index does not use. Without this and
    ``LAE_QLEVER_DATA_DIR`` rebuilds are not configured (``LAE-QLEVER-002``).
    """

    qlever_rebuild_host: str = "localhost"
    """Host part of the URL of an index a rebuild started (it runs on the scheduler's host)."""

    qlever_rebuild_disk_factor: Annotated[float, Field(gt=0)] = 2.0
    """A rebuild starts only with this many times the active managed index's size free."""

    qlever_rebuild_export_workers: Annotated[int, Field(ge=1)] | None = None
    """Worker processes of a rebuild's export (``LAE_QLEVER_REBUILD_EXPORT_WORKERS``).

    Unset: half the CPUs, at least 1, because the live index usually runs on the same host.
    ``lae bootstrap export-nt`` is not affected (``--workers``, default one per CPU).
    """

    search_facet_slots: Annotated[int, Field(ge=1, le=64)] = 4
    """Facet counts one ``api`` process asks QLever at the same time (``LAE_SEARCH_FACET_SLOTS``;
    ADR-0074); further ones wait their turn.

    Keep ``api`` processes times this value at or below a third of ``QLEVER_NUM_THREADS`` (at
    least 1), so that threads stay free for result pages, updates and ``/sparql``: with 14 threads
    4 for one process, 2 each for two.
    """

    sync_metrics_host: str = "127.0.0.1"
    """Interface the sync worker's ``GET /metrics`` listener binds to (Step 1.11)."""

    sync_metrics_port: int | None = None
    """Port of the sync worker's ``GET /metrics`` listener; unset means no listener."""

    base_uri: str = "http://localhost:8000/id/"
    """Prefix of public record URIs: ``<base_uri><uuid>``."""

    context_version: int = 1
    """Version of the pinned Linked Art ``@context`` (``profiles/context/v<N>.json``)."""

    label_language: str = "en"
    """Language preferred for a record's derived ``_label`` and for ``entity_labels.default_label``
    (Step 1.19a).

    One of the 57 tags of ``lae.labels.langtags.AAT_LANGUAGE_TAGS`` (``en``, ``fr``, ``de``, ...);
    case, surrounding whitespace and ISO 639-2 codes are normalized (``fra`` gives ``fr``), and
    any other value stops the process when it starts. Every process of an installation must have
    the same value; changing it means restarting ``api`` and ``crdt-ws`` together, then running
    ``lae relabel``, which recomputes ``entity_labels.default_label`` under the new value (Step
    1.19b). The AAT seed and the vocabulary bundle follow it too; published records keep their
    stored ``_label`` until they are next published.
    """

    draft_ttl_days: Annotated[int, Field(ge=1)] = 5
    """Days without activity after which a draft is discarded (decision B7; at least 1)."""

    merge_referrer_limit: Annotated[int, Field(ge=1)] = 250
    """Most records one merge may rewrite (``LAE_MERGE_REFERRER_LIMIT``; Step 2.6, ADR-0045).

    A merge whose source more records refer to is refused (409 ``LAE-MERGE-004``), never split:
    the merge holds every referrer's row for its whole transaction. Raise it for a planned large
    merge.
    """

    batch_record_limit: Annotated[int, Field(ge=1)] = 10_000
    """Most records one batch edit may change (``LAE_BATCH_RECORD_LIMIT``; Step 2.8).

    A selection with more records is refused (409 ``LAE-BATCH-003``). A batch commits in chunks
    of 200 records, one transaction each, so the limit bounds the batch's size, not a lock.
    An import (Step 2.15) counts every input item against it, invalid ones too.
    """

    import_max_bytes: Annotated[int, Field(ge=1)] = 50 * 1024 * 1024
    """Most input bytes one import staging reads, after gzip decompression
    (``LAE_IMPORT_MAX_BYTES``; Step 2.15). More: 413 ``LAE-IMPORT-002``, nothing staged."""

    import_max_record_bytes: Annotated[int, Field(ge=1)] = 1024 * 1024
    """Largest ``canonical_json`` of one built import document (``LAE_IMPORT_MAX_RECORD_BYTES``).
    More: ``LAE-IMPORT-017`` on the item."""

    draft_validation_interval_seconds: Annotated[int, Field(ge=1)] = 60
    """How often the scheduler refreshes draft validation summaries (Step 2.9, ADR-0050)."""

    draft_validation_quiet_seconds: Annotated[int, Field(ge=0)] = 30
    """A draft is re-checked only once it has had no activity for this long."""

    draft_validation_batch: Annotated[int, Field(ge=1)] = 200
    """Most drafts one refresh run checks (oldest activity first)."""

    draft_validation_max_age_hours: Annotated[int, Field(ge=1)] = 24
    """A current summary older than this is checked again (facts about other records change)."""

    api_host: str = "127.0.0.1"
    """Interface ``lae api`` binds to."""

    api_port: int = 8000
    """Port ``lae api`` listens on."""

    log_level: LogLevel = "info"
    """Minimum level of the structured JSON logs every process writes to stdout."""

    crdt_ws_url: str = "http://crdt-ws:8001"
    """Base URL at which ``api`` reaches the ``crdt-ws`` process (internal RPC, Step 1.8)."""

    crdt_ws_host: str = "127.0.0.1"
    """Interface ``lae crdt-ws`` binds to (WebSocket and internal RPC share the listener)."""

    crdt_ws_port: int = 8001
    """Port ``lae crdt-ws`` listens on."""

    crdt_room_idle_seconds: int = 600
    """Seconds without a connection or a write after which a room leaves memory (decision B5)."""

    allowed_origins: Annotated[list[str], NoDecode] = []
    """Browser origins (``scheme://host[:port]``, comma-separated) that may open a draft room.

    The origin of ``base_uri`` is always allowed, and any loopback origin when ``env`` is
    ``development``. Set this when the editor is served from another origin than the record
    URIs. ``crdt-ws`` refuses a WebSocket handshake whose ``Origin`` is none of these.
    """

    egress_allow: Annotated[list[str], NoDecode] = []
    """Hosts user-supplied URLs may be fetched from (comma-separated; ADR-0054).

    Each entry is a host name, which covers its subdomains (``example.org``, ``*.example.org``),
    or an IP network in CIDR form. Empty means any host the deny list and the fixed blocks allow.
    The Resource Introspection Proxy uses it (Step 2.12); ``system_settings`` takes over in Step
    2.17. No entry opens a private, loopback, link-local or other blocked address.
    """

    egress_deny: Annotated[list[str], NoDecode] = []
    """Hosts user-supplied URLs are never fetched from (comma-separated; checked before the
    allow list; same entry syntax as ``egress_allow``)."""

    metrics_token: SecretStr | None = None
    """Bearer token ``GET /metrics`` of ``api`` requires (Step 2.17).

    Unset: ``/metrics`` answers 404, except with ``LAE_ENV`` ``development`` or ``test``, where
    a request from a loopback address without ``X-Forwarded-For`` is served. Prometheus sends
    it with ``authorization: {credentials: <token>}``.
    """

    trusted_proxies: Annotated[list[str], NoDecode] = []
    """Addresses or CIDR networks of the reverse proxies in front of ``api`` (comma-separated).

    Only when the peer address is one of them does ``X-Forwarded-For`` name the client (the
    rate limit of the public ``/sparql`` proxy is per client address). Empty: the peer address
    is the client.
    """

    internal_token: SecretStr | None = None
    """Shared secret for ``/internal/`` endpoints, sent as ``X-Internal-Token`` (conventions §2)."""

    oidc_issuer: str | None = None
    """OpenID Connect issuer URL for human login (Step 1.7)."""

    oidc_client_id: str | None = None
    """OpenID Connect client id registered with the issuer."""

    oidc_client_secret: SecretStr | None = None
    """OpenID Connect client secret."""

    github_client_id: str | None = None
    """Client id of the GitHub OAuth App; GitHub login is enabled when it and the secret are set."""

    github_client_secret: SecretStr | None = None
    """Client secret of the GitHub OAuth App."""

    github_allowed_orgs: Annotated[list[str], NoDecode] = []
    """GitHub organizations whose active members may sign in (comma-separated; ADR-0026)."""

    github_allowed_users: Annotated[list[str], NoDecode] = []
    """GitHub logins that may sign in (comma-separated); with no allowlist, anyone may."""

    session_secret: SecretStr | None = None
    """Key that signs the session cookie (Step 1.7)."""

    dev_user: str | None = None
    """Development login bypass, ``<email>:<Role>[,<Role>...]``; refused in ``production``."""

    reader_assets_dir: Path | None = None
    """Built Public Reader script (``corepack pnpm build:reader``); default
    ``frontend/dist-reader`` in the repository (``lae.reader.assets``, Step 1.21)."""

    vocab_shapes_file: Path | None = None
    """Where ``lae vocab import`` and the Vocabulary Manager's writes put the Value Set policy as
    SHACL; default ``profiles/shapes/_generated_vocab.ttl`` (``lae.vocab.shapes``, Step 2.4)."""

    sidecar_dir: Path | None = None
    """Where sidecar datasets live on disk: per dataset id, the source adapters' raw cache, the
    uploads, and each loaded version's N-Quads and report; default ``deploy/data/sidecars`` in
    the repository (git-ignored; ``lae.sidecar.datasets``, Step 2.14). The admin API loads
    server-side files only from inside it."""

    backup_stanza: str | None = None
    """pgBackRest stanza of this installation's database (``deploy/pgbackrest/pgbackrest.conf``,
    Step 2.19). Unset: backups are not configured, the scheduler registers no backup job and
    ``POST /api/admin/backups`` answers 409 ``LAE-OPS-013``."""

    backup_command: str = "pgbackrest"
    """How ``backup``, ``info`` and ``repo-get`` run pgBackRest, split like a shell word list;
    in production usually ``sudo -n -u postgres /usr/bin/pgbackrest`` (deploy/README.md)."""

    backup_restore_command: str | None = None
    """How the verify job runs ``pgbackrest restore`` into its scratch cluster, which belongs to
    this process's user; default ``backup_command``. In production ``/usr/bin/pgbackrest``."""

    backup_config: Path | None = None
    """pgBackRest configuration file (``--config``); default pgBackRest's own search."""

    backup_pg_bin_dir: Path | None = None
    """Directory of ``initdb`` and ``pg_ctl`` for the verify job's scratch cluster (the server's
    major version); default ``PATH``, then ``pg_config --bindir``."""

    backup_scratch_dir: Path | None = None
    """Where the verify job creates its scratch cluster (a full restore: needs the database's
    size free); default the system temporary directory."""

    backup_verify_port: Annotated[int, Field(ge=1024, le=65535)] = 5499
    """Port of the verify job's scratch cluster; the job refuses to run while it is in use."""

    backup_timeout_seconds: Annotated[int, Field(ge=60)] = 6 * 3600
    """Longest a ``pgbackrest backup`` may run before it is stopped and the job fails."""

    backup_verify_timeout_seconds: Annotated[int, Field(ge=60)] = 3 * 3600
    """Longest the verify job's restore plus recovery may take."""

    @field_validator(
        "github_allowed_orgs",
        "github_allowed_users",
        "allowed_origins",
        "egress_allow",
        "egress_deny",
        "trusted_proxies",
        mode="before",
    )
    @classmethod
    def _split_list(cls, value: object) -> object:
        """Read a comma- or whitespace-separated string (the environment's form) as a list."""
        if isinstance(value, str):
            return [item for item in value.replace(",", " ").split() if item]
        return value

    @field_validator("qlever_rebuild_ports", mode="before")
    @classmethod
    def _split_ports(cls, value: object) -> object:
        """Read ``7011,7012`` (the environment's form) as two distinct ports."""
        if isinstance(value, str):
            if not value.strip():
                return None
            value = [item for item in value.replace(",", " ").split() if item]
        if isinstance(value, list | tuple):
            if len(value) != 2 or str(value[0]) == str(value[1]):
                raise ValueError("LAE_QLEVER_REBUILD_PORTS needs two different ports")
            return tuple(value)
        return value

    @field_validator("metrics_token", "internal_token", mode="before")
    @classmethod
    def _empty_token_is_unset(cls, value: object) -> object:
        """Read an empty token (``LAE_METRICS_TOKEN=`` in an env file) as no token.

        An empty secret would be equal to the empty credential of a request that sends none:
        ``Authorization: Bearer`` for ``/metrics``, no ``X-Internal-Token`` for ``/internal/``.
        """
        if isinstance(value, str) and not value.strip():
            return None
        if isinstance(value, SecretStr) and not value.get_secret_value().strip():
            return None
        return value

    @field_validator("egress_allow", "egress_deny")
    @classmethod
    def _check_egress_rules(cls, value: list[str]) -> list[str]:
        """Every entry must be a host name or an IP network (``lae.net.egress.HostRule``)."""
        from lae.net.egress import parse_rules

        parse_rules(value)
        return value

    @field_validator("trusted_proxies")
    @classmethod
    def _check_trusted_proxies(cls, value: list[str]) -> list[str]:
        """Every entry must be an IP address or network."""
        for entry in value:
            ipaddress.ip_network(entry, strict=False)  # ValueError names the entry
        return value

    @field_validator("label_language", mode="before")
    @classmethod
    def _check_label_language(cls, value: object) -> str:
        """Normalize the tag (``normalize_tag``); accept only a language of the AAT table."""
        tag = normalize_tag(value) if isinstance(value, str) else None
        if tag is None or tag not in LABEL_LANGUAGES:
            raise ValueError(f"{value!r} is not one of the tags of AAT_LANGUAGE_TAGS")
        return tag


LABEL_LANGUAGES: frozenset[str] = frozenset(AAT_LANGUAGE_TAGS.values())
"""The values ``Settings.label_language`` accepts: the tags of the AAT language table."""


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return the process-wide settings, read from the environment once."""
    return Settings()
