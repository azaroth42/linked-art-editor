"""SQLAlchemy 2 declarative models for the core schema (``0001_core``) and its later migrations.

The migrations under ``backend/migrations/`` are the source of truth for the database; these
models mirror them exactly (``tests/db/test_migrations.py`` compares the two). Things the ORM
cannot express are only in the migration: TOAST ``lz4`` compression of ``records.data`` and the
``outbox_events`` ``NOTIFY`` trigger.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from enum import StrEnum
from typing import Any, Final

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    Enum,
    ForeignKey,
    Identity,
    Index,
    Integer,
    LargeBinary,
    MetaData,
    SmallInteger,
    Table,
    Text,
    UniqueConstraint,
    Uuid,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, TSVECTOR
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from uuid_utils.compat import uuid7

# Deterministic constraint and index names, so migrations can refer to them by name.
NAMING_CONVENTION = {
    "ix": "ix_%(column_0_N_label)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}

# Server-side defaults shared by several columns.
NOW = func.now()
EMPTY_JSON_OBJECT = text("'{}'::jsonb")
EMPTY_JSON_ARRAY = text("'[]'::jsonb")
EMPTY_ARRAY = text("'{}'")


class Base(DeclarativeBase):
    """Declarative base whose metadata uses :data:`NAMING_CONVENTION`."""

    metadata = MetaData(naming_convention=NAMING_CONVENTION)


def _pg_enum(enum_class: type[StrEnum], name: str) -> Enum:
    """Postgres enum type ``name`` storing the members' values (not their names)."""
    return Enum(
        enum_class,
        name=name,
        values_callable=lambda members: [member.value for member in members],
        validate_strings=True,
    )


class RecordStatus(StrEnum):
    """``records.status``: tombstones keep their row (spec §3.4)."""

    ACTIVE = "active"
    DELETED = "deleted"
    MERGED = "merged"


class EntityLabelStatus(StrEnum):
    """``entity_labels.status``."""

    PUBLISHED = "published"
    DRAFT = "draft"


class OutboxEventKind(StrEnum):
    """``outbox_events.kind``."""

    PUBLISH = "publish"
    DELETE = "delete"
    MERGE = "merge"
    SPLIT = "split"


class RevisionKind(StrEnum):
    """``record_revisions.kind`` (migrations ``0017``, ``0011``): what made the version.

    ``delete``: ADR-0044. The ``merge_*`` and ``unmerge_*`` kinds: ``lae.curation.merge``
    (ADR-0045); every such revision carries its batch's ``merge_batch_id``.
    """

    PUBLISH = "publish"
    DELETE = "delete"
    MERGE_SOURCE = "merge_source"
    MERGE_TARGET = "merge_target"
    MERGE_REFERRER = "merge_referrer"
    UNMERGE_SOURCE = "unmerge_source"
    UNMERGE_TARGET = "unmerge_target"
    UNMERGE_REFERRER = "unmerge_referrer"


class EditBatchKind(StrEnum):
    """``edit_batches.kind`` (migration ``0012``): what staged the batch (Step 2.8)."""

    FIND_REPLACE = "find_replace"
    IMPORT = "import"
    VOCAB_MIGRATE = "vocab_migrate"


class EditBatchStatus(StrEnum):
    """``edit_batches.status``: ``staged`` → ``committed`` → ``reverted``."""

    STAGED = "staged"
    COMMITTED = "committed"
    REVERTED = "reverted"


class OutboxEventStatus(StrEnum):
    """``outbox_events.status``; ``failed`` is the dead letter state (Phase 1 Step 1.11)."""

    PENDING = "pending"
    DONE = "done"
    FAILED = "failed"


class QaFindingSeverity(StrEnum):
    """``qa_findings.severity`` (Phase 3 Step 3.10)."""

    INFO = "info"
    WARNING = "warning"
    ERROR = "error"


class QaFindingStatus(StrEnum):
    """``qa_findings.status`` (Phase 3 Step 3.10)."""

    OPEN = "open"
    CLAIMED = "claimed"
    RESOLVED = "resolved"
    DISMISSED = "dismissed"


class UserKind(StrEnum):
    """``users.kind``: agents are service accounts (Phase 3 Step 3.4)."""

    HUMAN = "human"
    AGENT = "agent"


class Record(Base):
    """A published (or never-published, ``version = 0``) Linked Art record."""

    __tablename__ = "records"
    # Migration 0007: the draft reaper finds never-published records by age (Step 1.15).
    __table_args__ = (
        Index(
            "ix_records_unpublished_created_at",
            "created_at",
            postgresql_where=text("version = 0"),
        ),
        # Migration 0021: the concept records that name an address (lae.vocab.equivalents). A
        # query uses it only with this expression and this list of classes written out. The path is
        # spelled as PostgreSQL gives it back, so that the comparison with the database is exact.
        Index(
            "ix_records_concept_equivalents",
            text("""jsonb_path_query_array(data, '$."equivalent"[*]."id"'::jsonpath)"""),
            postgresql_using="gin",
            postgresql_with={"fastupdate": "off"},
            postgresql_where=text(
                "type IN ('Currency', 'Language', 'Material', 'MeasurementUnit', 'Type')"
            ),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid7)
    uri: Mapped[str] = mapped_column(Text, unique=True)
    type: Mapped[str] = mapped_column(Text, index=True)
    version: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    status: Mapped[RecordStatus] = mapped_column(
        _pg_enum(RecordStatus, "records_status"), server_default=RecordStatus.ACTIVE.value
    )
    etag: Mapped[str] = mapped_column(Text)
    data: Mapped[dict[str, Any]] = mapped_column(JSONB)
    context_version: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=NOW)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=NOW, onupdate=NOW
    )
    merged_into: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    # Migration 0006: epoch of the current or next draft; bumped by publish and discard (B6).
    draft_epoch: Mapped[int] = mapped_column(Integer, server_default=text("0"))


class RecordRevision(Base):
    """One published version of a record: zstd N-Triples and JSON-LD (append-only)."""

    __tablename__ = "record_revisions"
    __table_args__ = (UniqueConstraint("record_id", "version"),)

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    record_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("records.id"))
    version: Mapped[int] = mapped_column(Integer)
    ntriples_zstd: Mapped[bytes] = mapped_column(LargeBinary)
    jsonld_zstd: Mapped[bytes] = mapped_column(LargeBinary)
    context_version: Mapped[int] = mapped_column(Integer)
    authors: Mapped[list[uuid.UUID]] = mapped_column(ARRAY(Uuid), server_default=EMPTY_ARRAY)
    # Migration 0009: NULL for the revision of a bulk-loaded version, which nobody published.
    published_by: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    summary: Mapped[str] = mapped_column(Text, server_default="")
    accepted_warnings: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, server_default=EMPTY_JSON_ARRAY
    )
    merge_batch_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    split_batch_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=NOW)
    # Migration 0017: a delete writes a revision of its own (``lae.curation.delete``).
    kind: Mapped[RevisionKind] = mapped_column(
        _pg_enum(RevisionKind, "record_revisions_kind"),
        server_default=RevisionKind.PUBLISH.value,
    )


class RecordAlias(Base):
    """A URI a record was known by before it got its ``<base_uri><uuid>`` URI (ADR-0030).

    A bulk load re-mints every record that arrives with a URI from elsewhere and keeps that URI
    here. ``lae.aliases`` resolves an alias to its record; later loads rewrite references to an
    alias; ``lae.api.public`` redirects the aliases that lie on the editor's own host.
    """

    __tablename__ = "record_aliases"

    alias_uri: Mapped[str] = mapped_column(Text, primary_key=True)
    record_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("records.id", ondelete="CASCADE"), index=True
    )
    # What created the alias: ``bootstrap`` for ``lae bootstrap load``.
    source: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=NOW)


LABEL_PREFIX_LENGTH: Final = 256
"""Characters of the lower-cased ``default_label`` in ``ix_entity_labels_type_label_prefix`` (at
most 1,024 bytes of UTF-8). A query uses the index only with this same number written out."""


class EntityLabel(Base):
    """Label lookup row for a local record or a sidecar entity (spec §3.1, §3.2)."""

    __tablename__ = "entity_labels"
    __table_args__ = (
        # Migration 0005: the `lae autocomplete repair --since` reads the rows changed since a time.
        Index("ix_entity_labels_updated_at", "updated_at"),
        # Migration 0010: Value Set membership and metatype lookups (lae.vocab).
        Index("ix_entity_labels_vocab_ids", "vocab_ids", postgresql_using="gin"),
        Index("ix_entity_labels_metatype_uris", "metatype_uris", postgresql_using="gin"),
        # Migration 0019: the import's exact-label duplicate check (lae.batch.duplicates). Only a
        # prefix: a B-tree entry holds at most 2,704 bytes, and labels can be longer (issue #302).
        Index(
            "ix_entity_labels_type_label_prefix",
            "type",
            text(f'"left"(lower(default_label), {LABEL_PREFIX_LENGTH})'),
        ),
        # Migration 0014: the gazetteer's ILIKE over sidecar places (lae.search.gazetteer).
        Index(
            "ix_entity_labels_default_label_trgm",
            "default_label",
            postgresql_using="gin",
            postgresql_ops={"default_label": "gin_trgm_ops"},
        ),
    )

    uri: Mapped[str] = mapped_column(Text, primary_key=True)
    type: Mapped[str] = mapped_column(Text)
    labels: Mapped[dict[str, str]] = mapped_column(JSONB, server_default=EMPTY_JSON_OBJECT)
    default_label: Mapped[str] = mapped_column(Text)
    primary_classification: Mapped[str | None] = mapped_column(Text)
    metatype_uris: Mapped[list[str]] = mapped_column(ARRAY(Text), server_default=EMPTY_ARRAY)
    vocab_ids: Mapped[list[str]] = mapped_column(ARRAY(Text), server_default=EMPTY_ARRAY)
    source: Mapped[str] = mapped_column(Text, server_default="local")
    status: Mapped[EntityLabelStatus] = mapped_column(
        _pg_enum(EntityLabelStatus, "entity_labels_status"),
        server_default=EntityLabelStatus.PUBLISHED.value,
    )
    # Not in the Step 0.5 column list: `lae autocomplete repair --since` filters on it.
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=NOW, onupdate=NOW
    )
    # Migration 0010: how often QLever's default graph points at the entity (lae.vocab.usage).
    usage_count: Mapped[int] = mapped_column(Integer, server_default=text("0"))


class AutocompleteEntity(Base):
    """What an entity can be found by in autocomplete (migration ``0020``; contract 2.20c §2.1).

    Written by ``lae.autocomplete`` only. The rows of ``autocomplete_names`` and
    ``autocomplete_words`` are a function of ``names`` and ``class_code`` once ``pending`` is false.
    """

    __tablename__ = "autocomplete_entities"
    __table_args__ = (
        CheckConstraint("class >= 0", name="class"),
        Index("ix_autocomplete_entities_pending", "eid", postgresql_where=text("pending")),
    )

    eid: Mapped[int] = mapped_column(Integer, Identity(always=False), primary_key=True)
    uri: Mapped[str] = mapped_column(
        Text, ForeignKey("entity_labels.uri", ondelete="CASCADE"), unique=True
    )
    class_code: Mapped[int] = mapped_column("class", SmallInteger)
    names: Mapped[list[str]] = mapped_column(ARRAY(Text))
    born: Mapped[str | None] = mapped_column(Text)
    died: Mapped[str | None] = mapped_column(Text)
    parents: Mapped[dict[str, str | None] | None] = mapped_column(JSONB)
    pending: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))


def _entity_column() -> Column[int]:
    return Column(
        "eid",
        Integer,
        ForeignKey("autocomplete_entities.eid", ondelete="CASCADE"),
        nullable=False,
    )


# No primary key (contract 2.20c §2.1), so these are not ORM classes.
AUTOCOMPLETE_NAMES: Final = Table(
    "autocomplete_names",
    Base.metadata,
    _entity_column(),
    Column("class", SmallInteger, nullable=False),
    Column("len", SmallInteger, nullable=False),
    Column("key", Text(collation="C"), nullable=False),
    Column("lexemes", TSVECTOR, nullable=False),
    Index("ix_autocomplete_names_eid", "eid"),
    Index("ix_autocomplete_names_start", "class", "key", "len", "eid"),
    Index(
        "ix_autocomplete_names_lexemes",
        "lexemes",
        postgresql_using="gin",
        postgresql_with={"fastupdate": "off"},
    ),
)
"""One row for each distinct folded name of an entity (migration ``0020``)."""

AUTOCOMPLETE_WORDS: Final = Table(
    "autocomplete_words",
    Base.metadata,
    _entity_column(),
    Column("rank", Integer, nullable=False),
    Column("class", SmallInteger, nullable=False),
    Column("word", Text(collation="C"), nullable=False),
    Index("ix_autocomplete_words_eid", "eid"),
    Index("ix_autocomplete_words_word", "class", "word", "rank", "eid"),
    Index("ix_autocomplete_words_l2", "class", text('"left"(word, 2)'), "rank", "eid"),
    Index("ix_autocomplete_words_l3", "class", text('"left"(word, 3)'), "rank", "eid"),
)
"""One row for each entity and distinct folded word of its names (migration ``0020``)."""


class QaFinding(Base):
    """One quality finding about a record (Phase 3 Step 3.10 columns; created by ADR-0030).

    ``lae bootstrap load`` writes the JSON Schema failures of the records it loads anyway
    (``lae.bootstrap.findings``); the QA sweeps of Step 3.10 add theirs. A finding is keyed by
    ``(code, record_id, node_id)``, a missing ``node_id`` included.
    """

    __tablename__ = "qa_findings"
    __table_args__ = (
        Index(
            "uq_qa_findings_code_record_id_node_id",
            "code",
            "record_id",
            "node_id",
            unique=True,
            postgresql_nulls_not_distinct=True,
        ),
        Index("ix_qa_findings_status_code", "status", "code"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid7)
    code: Mapped[str] = mapped_column(Text)
    severity: Mapped[QaFindingSeverity] = mapped_column(
        _pg_enum(QaFindingSeverity, "qa_findings_severity")
    )
    record_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("records.id", ondelete="CASCADE"), index=True
    )
    node_id: Mapped[str | None] = mapped_column(Text)
    params: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=EMPTY_JSON_OBJECT)
    status: Mapped[QaFindingStatus] = mapped_column(
        _pg_enum(QaFindingStatus, "qa_findings_status"),
        server_default=QaFindingStatus.OPEN.value,
    )
    claimed_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    resolved_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    # The sweep, or the bulk load, that found it.
    sweep_run_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=NOW)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=NOW, onupdate=NOW
    )


class CrdtDraft(Base):
    """Compacted Yjs state of the one live draft of a record (decision B5)."""

    __tablename__ = "crdt_drafts"

    record_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("records.id", ondelete="CASCADE"), primary_key=True
    )
    draft_epoch: Mapped[int] = mapped_column(Integer)
    base_version: Mapped[int] = mapped_column(Integer)
    state: Mapped[bytes] = mapped_column(LargeBinary)
    contributors: Mapped[list[uuid.UUID]] = mapped_column(ARRAY(Uuid), server_default=EMPTY_ARRAY)
    last_activity_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=NOW)
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    last_update_id: Mapped[int] = mapped_column(BigInteger, server_default=text("0"))
    """Id of the last ``crdt_updates`` row appended to this draft; compaction keeps it."""


class CrdtUpdate(Base):
    """One Yjs update, persisted before broadcast and folded into ``crdt_drafts.state``."""

    __tablename__ = "crdt_updates"
    __table_args__ = (Index("ix_crdt_updates_record_id_id", "record_id", "id"),)

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    record_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("records.id", ondelete="CASCADE"))
    draft_epoch: Mapped[int] = mapped_column(Integer)
    update: Mapped[bytes] = mapped_column(LargeBinary)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=NOW)


class OutboxEvent(Base):
    """Transactional outbox row; an insert trigger sends ``NOTIFY outbox, '<id>'``."""

    __tablename__ = "outbox_events"
    __table_args__ = (
        Index(
            "ix_outbox_events_pending",
            "id",
            postgresql_where=text("status = 'pending'"),
        ),
        # Migration 0017: the unsynced set of the referrer check (lae.curation.referrers).
        Index(
            "ix_outbox_events_unsynced",
            "id",
            postgresql_where=text("status <> 'done'"),
        ),
        Index("ix_outbox_events_record_id_id", "record_id", "id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    kind: Mapped[OutboxEventKind] = mapped_column(_pg_enum(OutboxEventKind, "outbox_events_kind"))
    record_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    from_version: Mapped[int | None] = mapped_column(Integer)
    to_version: Mapped[int | None] = mapped_column(Integer)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=EMPTY_JSON_OBJECT)
    status: Mapped[OutboxEventStatus] = mapped_column(
        _pg_enum(OutboxEventStatus, "outbox_events_status"),
        server_default=OutboxEventStatus.PENDING.value,
    )
    attempts: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    last_error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=NOW)
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class SyncState(Base):
    """Key/value state of the sync pipeline, e.g. ``qlever_index_watermark``."""

    __tablename__ = "sync_state"

    key: Mapped[str] = mapped_column(Text, primary_key=True)
    value: Mapped[Any] = mapped_column(JSONB)


class User(Base):
    """A human (OIDC) or agent (service account) identity."""

    __tablename__ = "users"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid7)
    subject: Mapped[str | None] = mapped_column(Text, unique=True)
    display_name: Mapped[str] = mapped_column(Text)
    email: Mapped[str | None] = mapped_column(Text)
    kind: Mapped[UserKind] = mapped_column(
        _pg_enum(UserKind, "users_kind"), server_default=UserKind.HUMAN.value
    )
    is_active: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=NOW)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=NOW, onupdate=NOW
    )


class Role(Base):
    """A named set of permissions (spec §8.2); seeded by migration ``0002_auth_seed``."""

    __tablename__ = "roles"

    id: Mapped[int] = mapped_column(Integer, Identity(), primary_key=True)
    name: Mapped[str] = mapped_column(Text, unique=True)
    permissions: Mapped[list[str]] = mapped_column(ARRAY(Text), server_default=EMPTY_ARRAY)


class UserRole(Base):
    """Membership of a user in a role."""

    __tablename__ = "user_roles"

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    role_id: Mapped[int] = mapped_column(
        ForeignKey("roles.id", ondelete="CASCADE"), primary_key=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=NOW)


class ApiToken(Base):
    """A Personal Access Token or service-account token, stored as its SHA-256 hex digest."""

    __tablename__ = "api_tokens"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid7)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(Text)
    token_hash: Mapped[str] = mapped_column(Text, unique=True)
    scopes: Mapped[list[str]] = mapped_column(ARRAY(Text), server_default=EMPTY_ARRAY)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=NOW)


class VocabularyMode(StrEnum):
    """``vocabularies.mode`` (spec §7.1)."""

    ENUMERATED = "enumerated"
    RULE = "rule"


class Enforcement(StrEnum):
    """``vocabularies.enforcement`` and ``slot_vocabulary_bindings.enforcement`` (spec §7.3)."""

    STRICT = "strict"
    EXTENSIBLE = "extensible"
    ADVISORY = "advisory"


NULLABLE_JSONB = JSONB(none_as_null=True)
"""JSONB that stores Python ``None`` as SQL ``NULL`` rather than the JSON value ``null``."""

ENFORCEMENT_TYPE = _pg_enum(Enforcement, "vocabularies_enforcement")
"""The one Postgres enum type both enforcement columns use (migration ``0010``)."""


class Vocabulary(Base):
    """A Value Set (migration ``0010``; ``profiles/vocab/*.yaml``)."""

    __tablename__ = "vocabularies"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    label: Mapped[dict[str, str]] = mapped_column(JSONB)
    scope_note: Mapped[dict[str, str] | None] = mapped_column(NULLABLE_JSONB)
    mode: Mapped[VocabularyMode] = mapped_column(_pg_enum(VocabularyMode, "vocabularies_mode"))
    rule: Mapped[dict[str, list[str]] | None] = mapped_column(NULLABLE_JSONB)
    enforcement: Mapped[Enforcement] = mapped_column(ENFORCEMENT_TYPE)
    version: Mapped[int] = mapped_column(Integer, server_default=text("1"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=NOW)
    updated_by: Mapped[uuid.UUID | None] = mapped_column(Uuid)


class VocabularyTerm(Base):
    """One term of a Value Set, at ``position`` in its ordered list."""

    __tablename__ = "vocabulary_terms"

    vocabulary_id: Mapped[str] = mapped_column(
        ForeignKey("vocabularies.id", ondelete="CASCADE"), primary_key=True
    )
    uri: Mapped[str] = mapped_column(Text, primary_key=True)
    position: Mapped[int] = mapped_column(Integer)
    is_default: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    deprecated: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    scope_note: Mapped[dict[str, str] | None] = mapped_column(NULLABLE_JSONB)
    label_override: Mapped[dict[str, str] | None] = mapped_column(NULLABLE_JSONB)
    flags: Mapped[dict[str, Any] | None] = mapped_column(NULLABLE_JSONB)


class SlotVocabularyBinding(Base):
    """Binds a Value Set to the values at ``(entity_class, property_path)`` (register C4)."""

    __tablename__ = "slot_vocabulary_bindings"
    __table_args__ = (
        UniqueConstraint(
            "entity_class",
            "property_path",
            "vocabulary_id",
            name="uq_slot_vocabulary_bindings_class_path_vocabulary",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    entity_class: Mapped[str] = mapped_column(Text)
    property_path: Mapped[str] = mapped_column(Text)
    vocabulary_id: Mapped[str] = mapped_column(ForeignKey("vocabularies.id"))
    enforcement: Mapped[Enforcement | None] = mapped_column(ENFORCEMENT_TYPE)
    """``None``: the Value Set's own enforcement applies."""


class VocabularyMembership(Base):
    """A URI that belongs to a Value Set, as last computed by ``refresh_membership``."""

    __tablename__ = "vocabulary_membership"

    vocabulary_id: Mapped[str] = mapped_column(
        ForeignKey("vocabularies.id", ondelete="CASCADE"), primary_key=True
    )
    uri: Mapped[str] = mapped_column(Text, primary_key=True)
    refreshed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=NOW)


class MergeBatch(Base):
    """One merge of a record into another, with its manifest (migration ``0011``, ADR-0045).

    ``manifest`` (format 1, ``lae.curation.merge``) is written once by the merge and never
    changed; ``reverted_at``, ``reverted_by`` and ``unmerge_report`` are set together by the
    unmerge.
    """

    __tablename__ = "merge_batches"
    __table_args__ = (
        CheckConstraint("source_record_id <> target_record_id", name="source_is_not_target"),
        CheckConstraint("(reverted_at IS NULL) = (reverted_by IS NULL)", name="reverted_together"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid7)
    source_record_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("records.id"), index=True)
    target_record_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("records.id"), index=True)
    executed_by: Mapped[uuid.UUID] = mapped_column(Uuid)
    executed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=NOW)
    manifest: Mapped[dict[str, Any]] = mapped_column(JSONB)
    reverted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reverted_by: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    unmerge_report: Mapped[dict[str, Any] | None] = mapped_column(NULLABLE_JSONB)


class EditBatch(Base):
    """One batch edit of many records (migration ``0012``, Step 2.8, ``lae.batch.service``).

    ``manifest`` (the operation and every record it changes, with ``version_before``) is written
    once when the batch is staged and never changed. ``commit_report`` and ``revert_report``
    grow chunk by chunk, in the transactions that write the versions they report.
    """

    __tablename__ = "edit_batches"
    __table_args__ = (
        CheckConstraint(
            "(committed_at IS NULL) = (committed_by IS NULL)", name="committed_together"
        ),
        CheckConstraint("(reverted_at IS NULL) = (reverted_by IS NULL)", name="reverted_together"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid7)
    kind: Mapped[EditBatchKind] = mapped_column(_pg_enum(EditBatchKind, "edit_batches_kind"))
    created_by: Mapped[uuid.UUID] = mapped_column(Uuid, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=NOW)
    status: Mapped[EditBatchStatus] = mapped_column(
        _pg_enum(EditBatchStatus, "edit_batches_status"),
        server_default=EditBatchStatus.STAGED.value,
    )
    manifest: Mapped[dict[str, Any]] = mapped_column(JSONB)
    committed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    committed_by: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    reverted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reverted_by: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    commit_report: Mapped[dict[str, Any] | None] = mapped_column(NULLABLE_JSONB)
    revert_report: Mapped[dict[str, Any] | None] = mapped_column(NULLABLE_JSONB)


class EditBatchItemKind(StrEnum):
    """``edit_batch_items.kind`` (migration ``0015``, Step 2.15)."""

    CREATE = "create"
    UPDATE = "update"
    INVALID = "invalid"


class EditBatchItemDecision(StrEnum):
    """``edit_batch_items.decision``: what the commit does with a create item."""

    CREATE = "create"
    SKIP = "skip"
    LINK = "link"


class EditBatchItem(Base):
    """One staged item of an import batch (migration ``0015``, ``lae.batch.importing``).

    ``record_id`` is minted at staging for a ``create`` item (ADR-0056 item 1), the record to
    update for an ``update`` item, ``NULL`` for an ``invalid`` one. ``commit_outcome`` and
    ``revert_outcome`` are written in the chunk transaction that decides the item.
    """

    __tablename__ = "edit_batch_items"
    __table_args__ = (
        CheckConstraint("(kind = 'invalid') = (record IS NULL)", name="record_built"),
        CheckConstraint("(kind = 'create') = (decision IS NOT NULL)", name="decision_for_create"),
        CheckConstraint("(duplicate_of IS NULL) OR (kind = 'create')", name="duplicate_for_create"),
        Index(
            "ux_edit_batch_items_record",
            "batch_id",
            "record_id",
            unique=True,
            postgresql_where=text("kind <> 'invalid'"),
        ),
    )

    batch_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("edit_batches.id", ondelete="CASCADE"), primary_key=True
    )
    seq: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    source: Mapped[str] = mapped_column(Text)
    kind: Mapped[EditBatchItemKind] = mapped_column(
        _pg_enum(EditBatchItemKind, "edit_batch_items_kind")
    )
    record_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    version_before: Mapped[int | None] = mapped_column(Integer)
    source_uri: Mapped[str | None] = mapped_column(Text)
    record: Mapped[dict[str, Any] | None] = mapped_column(NULLABLE_JSONB)
    diagnostics: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, server_default=EMPTY_JSON_ARRAY
    )
    candidates: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, server_default=EMPTY_JSON_ARRAY)
    duplicate_of: Mapped[str | None] = mapped_column(Text)
    decision: Mapped[EditBatchItemDecision | None] = mapped_column(
        _pg_enum(EditBatchItemDecision, "edit_batch_items_decision")
    )
    commit_outcome: Mapped[dict[str, Any] | None] = mapped_column(NULLABLE_JSONB)
    revert_outcome: Mapped[dict[str, Any] | None] = mapped_column(NULLABLE_JSONB)


class CommentThreadStatus(StrEnum):
    """``comment_threads.status`` (migration ``0013``, Step 2.9)."""

    OPEN = "open"
    RESOLVED = "resolved"


class WatchTargetKind(StrEnum):
    """``watchlists.target_kind`` (migration ``0013``): what a watch names (spec §4).

    ``target_id`` is the record's UUID for ``record`` and ``set`` (a Set is a record), the Value
    Set's id for ``vocabulary``.
    """

    RECORD = "record"
    SET = "set"
    VOCABULARY = "vocabulary"


class DraftValidationStatus(StrEnum):
    """``draft_validations.status``: the summary of ``check_bundle`` on one draft state."""

    OK = "ok"
    WARNINGS = "warnings"
    VIOLATIONS = "violations"
    BLOCKED = "blocked"


class CommentThread(Base):
    """A discussion anchored to a record URI or one of its node IRIs (spec §4, Step 2.9)."""

    __tablename__ = "comment_threads"
    __table_args__ = (
        CheckConstraint("(resolved_at IS NULL) = (resolved_by IS NULL)", name="resolved_together"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid7)
    record_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("records.id", ondelete="CASCADE"), index=True
    )
    anchor_iri: Mapped[str] = mapped_column(Text)
    status: Mapped[CommentThreadStatus] = mapped_column(
        _pg_enum(CommentThreadStatus, "comment_threads_status"),
        server_default=CommentThreadStatus.OPEN.value,
    )
    created_by: Mapped[uuid.UUID] = mapped_column(Uuid)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=NOW)
    resolved_by: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Comment(Base):
    """One comment of a thread; ``mentions`` are the user ids the client resolved."""

    __tablename__ = "comments"
    __table_args__ = (Index("ix_comments_thread_id_created_at", "thread_id", "created_at"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid7)
    thread_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("comment_threads.id", ondelete="CASCADE")
    )
    author_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    body: Mapped[str] = mapped_column(Text)
    mentions: Mapped[list[uuid.UUID]] = mapped_column(ARRAY(Uuid), server_default=EMPTY_ARRAY)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=NOW)


class Watch(Base):
    """One watch of a user on a record, a Set or a Value Set (``watchlists``)."""

    __tablename__ = "watchlists"
    __table_args__ = (Index("ix_watchlists_target", "target_kind", "target_id"),)

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    target_kind: Mapped[WatchTargetKind] = mapped_column(
        _pg_enum(WatchTargetKind, "watch_target_kind"), primary_key=True
    )
    target_id: Mapped[str] = mapped_column(Text, primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=NOW)


DRAFT_EVENT_TYPES = ("draft_started", "draft_expiring")
"""The notification types stored at most once per user, record and draft epoch."""


class Notification(Base):
    """One in-app notification: a typed ``payload`` (ids, numbers, enums), never prose."""

    __tablename__ = "notifications"
    __table_args__ = (
        Index("ix_notifications_user_id_id", "user_id", text("id DESC")),
        Index("ix_notifications_unread", "user_id", "id", postgresql_where=text("read_at IS NULL")),
        Index(
            "ux_notifications_draft_once",
            "user_id",
            "event_type",
            text("(payload ->> 'record_id')"),
            text("(payload ->> 'draft_epoch')"),
            unique=True,
            postgresql_where=text("event_type IN ('draft_started', 'draft_expiring')"),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    event_type: Mapped[str] = mapped_column(Text)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=NOW)


class DraftValidation(Base):
    """The validation summary of one draft state (``lae.collab.summary``, ADR-0050).

    Valid only for the ``(draft_epoch, last_update_id)`` it names. No foreign key: one would
    take ``FOR KEY SHARE`` on the ``records`` row, and the refresher stays out of the record lock
    order (ADR-0044). Orphans are pruned by the refresher.
    """

    __tablename__ = "draft_validations"

    record_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    draft_epoch: Mapped[int] = mapped_column(Integer)
    last_update_id: Mapped[int] = mapped_column(BigInteger)
    status: Mapped[DraftValidationStatus] = mapped_column(
        _pg_enum(DraftValidationStatus, "draft_validation_status")
    )
    violations: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    warnings: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    code: Mapped[str | None] = mapped_column(Text)
    checked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=NOW)


class SidecarDatasetStatus(StrEnum):
    """``sidecar_datasets.status`` (migration ``0014``, Step 2.14)."""

    LOADING = "loading"
    ACTIVE = "active"
    FAILED = "failed"
    UNLOADED = "unloaded"


SIDECAR_DATASET_IDS: tuple[str, ...] = ("aat", "ulan", "tgn", "wikidata", "geonames")
"""The datasets ``sidecar_datasets.id`` admits (spec: AAT, ULAN, TGN, the Wikidata subset,
GeoNames); each is also the ``entity_labels.source`` of its entities."""


class SidecarDataset(Base):
    """One authority dataset loaded beside the records (``lae.sidecar``, Step 2.14, ADR-0057).

    ``graph_iri`` is the live QLever graph (``urn:graph:sidecar:<id>:<version>``) and ``version``
    the version in it. A load that is running or failed leaves both alone and says so in
    ``status`` and ``manifest``.
    """

    __tablename__ = "sidecar_datasets"
    __table_args__ = (
        CheckConstraint(
            "id IN ('aat', 'ulan', 'tgn', 'wikidata', 'geonames')", name="known_dataset"
        ),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    version: Mapped[str | None] = mapped_column(Text)
    graph_iri: Mapped[str | None] = mapped_column(Text)
    entity_count: Mapped[int] = mapped_column(BigInteger, server_default=text("0"))
    loaded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    status: Mapped[SidecarDatasetStatus] = mapped_column(
        _pg_enum(SidecarDatasetStatus, "sidecar_datasets_status"),
        server_default=SidecarDatasetStatus.UNLOADED.value,
    )
    manifest: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=EMPTY_JSON_OBJECT)


class SystemSetting(Base):
    """One setting an administrator changed from its default (migration ``0016``, Step 2.17).

    Written only by ``lae.settings_store.SettingsStore.set``, which bumps ``version`` and writes
    an ``admin_audit_log`` row in the same transaction. A key without a row has its default.
    """

    __tablename__ = "system_settings"
    __table_args__ = (CheckConstraint("version >= 1", name="version_positive"),)

    key: Mapped[str] = mapped_column(Text, primary_key=True)
    value: Mapped[Any] = mapped_column(JSONB)
    version: Mapped[int] = mapped_column(Integer, server_default=text("1"))
    updated_by: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=NOW)


class AdminAuditEntry(Base):
    """One administrative change (``lae.admin.audit``); the table is append-only (ADR-0058).

    ``actor_id`` has no foreign key: the log outlives its users and is never updated.
    """

    __tablename__ = "admin_audit_log"
    __table_args__ = (Index("ix_admin_audit_log_action_target", "action", "target"),)

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    actor_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    action: Mapped[str] = mapped_column(Text)
    target: Mapped[str] = mapped_column(Text)
    before: Mapped[Any | None] = mapped_column(NULLABLE_JSONB)
    after: Mapped[Any | None] = mapped_column(NULLABLE_JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=NOW)


class BackupJobKind(StrEnum):
    """``backup_jobs.kind`` (migration ``0016``; Step 2.19 writes the rows)."""

    SCHEDULED = "scheduled"
    ON_DEMAND = "on_demand"
    VERIFY = "verify"


class BackupJobStatus(StrEnum):
    """``backup_jobs.status``."""

    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"


class BackupJob(Base):
    """One backup or restore-verification run (Step 2.19)."""

    __tablename__ = "backup_jobs"
    __table_args__ = (Index("ix_backup_jobs_created_at", text("created_at DESC")),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid7)
    kind: Mapped[BackupJobKind] = mapped_column(_pg_enum(BackupJobKind, "backup_jobs_kind"))
    status: Mapped[BackupJobStatus] = mapped_column(
        _pg_enum(BackupJobStatus, "backup_jobs_status"),
        server_default=BackupJobStatus.QUEUED.value,
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    location: Mapped[str | None] = mapped_column(Text)
    checksum: Mapped[str | None] = mapped_column(Text)
    reason: Mapped[str | None] = mapped_column(Text)
    log: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=NOW)
    # Migration 0018: the run's facts as data (``lae.backup.jobs.BackupDetails``).
    details: Mapped[dict[str, Any] | None] = mapped_column(NULLABLE_JSONB)
