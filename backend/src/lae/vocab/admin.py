"""The Vocabulary Manager's reads and writes (Phase 2 Step 2.4; spec §7.4).

Every function runs in the caller's transaction and leaves the commit to it
(``lae.api.vocab_admin``), so that a write, its audit entry (``lae.admin.audit``) and the
regenerated SHACL policy (``render_shapes``, which fails the write if a binding cannot be
expressed) stand or fall together.

**Definitions.** ``put_value_set`` creates a Value Set or replaces its definition (label, scope
note, mode, enforcement, rule, and, when given, its terms); ``put_terms`` replaces its ordered
term list. Both validate the result against the Value Set file schema
(``profiles/vocab/_schema.json``, the same rules as ``lae vocab import``: an enumerated set needs
at least one term and no rule, a rule set needs a rule) and reject a term URI listed twice
(``VocabWriteError`` with ``{path, keyword}`` problems). A write that changes nothing is not
made; any other increments ``version`` (the schema: "increment on every change") and moves
``updated_at``, which is the registry version: the bundle's ``ETag``, the compiled validation
rules (``lae.validation.vocab_rules``) and the editors' pickers follow it. The membership of an
enumerated set is its terms and is refreshed at once; a rule set's membership needs QLever and is
refreshed by ``refresh`` (``POST /api/vocab/{id}/refresh``).

**Deletion.** ``delete_value_set`` refuses a Value Set any binding names
(``ValueSetBoundError``); otherwise its terms and membership go with it and its id leaves every
``entity_labels.vocab_ids``.

**Bindings.** ``put_bindings`` replaces the full list: each binding is checked against the
schema, against the registry (its Value Set exists), for duplicates, and against the pinned
context (every key and class filter of its path has an IRI, as the generated shapes need). The
Value Sets whose bindings were added, removed or changed get a new ``updated_at``.

**Usage.** ``term_usage`` counts, for each term of a Value Set, the triples of the default graph
(the published records; sidecar graphs do not count, as in ``lae.vocab.usage``) whose object is
the term, with one grouped QLever query per ``USAGE_CHUNK`` terms. Without QLever it answers the
nightly ``entity_labels.usage_count`` instead. No database connection is held while QLever answers
(``release_connection``, issue #306).

**Import and export.** ``import_files`` writes uploaded ``*.yaml`` files (or the ``*.yaml``
members of uploaded zip files) into a temporary directory and runs ``load_from_yaml`` on it;
``export_zip`` is ``lae vocab export`` as a zip archive.
"""

from __future__ import annotations

import io
import tempfile
import zipfile
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import replace
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import Any, Final
from uuid import UUID

from jsonschema import Draft202012Validator
from pydantic import BaseModel
from sqlalchemy import Text, any_, bindparam, delete, func, select, text, update
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.ext.asyncio import AsyncSession

from lae.admin.audit import write_admin_audit
from lae.db.models import (
    Enforcement,
    EntityLabel,
    SlotVocabularyBinding,
    Vocabulary,
    VocabularyMembership,
    VocabularyMode,
)
from lae.db.session import release_connection
from lae.profiles.paths import PathSyntaxError, parse_path
from lae.profiles.validation import SCHEMA_FILE, load_schema
from lae.sparql import DEFAULT_GRAPH, GraphPattern, GroupBy, SelectQuery, Triple, Values, iri
from lae.sync.qlever_client import QLeverClient
from lae.validation.shacl import class_iri
from lae.vocab.loader import (
    FILE_SUFFIX,
    RULE_KEYS,
    SCHEMA_PATH,
    BindingDef,
    ImportSummary,
    TermDef,
    ValueSetDef,
    binding_yaml,
    load_from_yaml,
    read_registry,
    value_set_yaml,
    write_value_set,
    write_vocab_dir,
)
from lae.vocab.membership import UnknownVocabularyError, refresh_membership, write_members
from lae.vocab.service import (
    EnforcementName,
    ModeName,
    build_bundle,
    get_bundle,
    registry_version,
)
from lae.vocab.shapes import ShapesGenerationError, predicate_iri, render_vocab_shapes

LangMap = dict[str, str]

USAGE_CHUNK: Final = 200
"""Terms counted per QLever query."""

MAX_IMPORT_BYTES: Final = 10 * 1024 * 1024
"""Most bytes of YAML one import may hold (all files, unpacked)."""

YAML_SUFFIXES: Final = (".yaml", ".yml")
ZIP_SUFFIX: Final = ".zip"
EXPORT_NAME: Final = "vocab-export.zip"

_ARRAY = ARRAY(Text)


# --- request and response bodies ----------------------------------------------------------------


class RuleBody(BaseModel):
    """The membership rule of a rule Value Set (all four keys; ``[]`` for none)."""

    metatype_uris: list[str] = []
    broader_roots: list[str] = []
    exclusions: list[str] = []
    classes: list[str] = []


class TermBody(BaseModel):
    """One term of a Value Set as the Vocabulary Manager edits it."""

    uri: str
    label: LangMap | None = None
    """The curated label (``label_override``); ``None``: the label comes from ``entity_labels``."""
    scope_note: LangMap | None = None
    is_default: bool = False
    deprecated: bool = False
    flags: dict[str, Any] | None = None


class ValueSetBody(BaseModel):
    """Body of ``PUT /api/vocab/{id}``."""

    label: LangMap
    scope_note: LangMap | None = None
    mode: ModeName
    enforcement: EnforcementName
    rule: RuleBody | None = None
    """Required for a rule set, absent for an enumerated one."""
    terms: list[TermBody] | None = None
    """The full ordered term list; ``None`` keeps the stored terms (none for a new set)."""


class BindingBody(BaseModel):
    """One binding of ``PUT /api/vocab/bindings`` (and of ``AdminValueSet``)."""

    entity_class: str
    property_path: str
    vocabulary_id: str
    enforcement: EnforcementName | None = None
    """The binding's own level; ``None`` inherits the Value Set's."""


class AdminTerm(TermBody):
    """A term with the label the editors show for it."""

    default_label: str
    """The bundle's resolved label (the curated one, else ``entity_labels``, else the URI)."""


class AdminValueSet(BaseModel):
    """Body of ``GET`` / ``PUT /api/vocab/{id}`` and ``PUT /api/vocab/{id}/terms``."""

    id: str
    version: int
    label: LangMap
    scope_note: LangMap | None
    mode: ModeName
    enforcement: EnforcementName
    rule: RuleBody | None
    terms: list[AdminTerm]
    bindings: list[BindingBody]
    """The bindings that name this Value Set."""
    members: int
    """Rows in ``vocabulary_membership``."""
    updated_at: datetime


class TermUsage(BaseModel):
    """One answer of ``GET /api/vocab/{id}/usage``."""

    uri: str
    count: int


class RefreshResult(BaseModel):
    """Body of ``POST /api/vocab/{id}/refresh``."""

    vocabulary_id: str
    count: int


class ImportResult(BaseModel):
    """Body of ``POST /api/vocab/import`` (``ImportSummary.as_json``)."""

    files: int
    value_sets: int
    created: list[str]
    updated: list[str]
    unchanged: int
    bindings: int
    bindings_created: int
    bindings_updated: int
    membership: dict[str, int]


# --- errors -------------------------------------------------------------------------------------


class VocabWriteError(ValueError):
    """A definition, term list or binding list is invalid; ``problems`` are ``{path, keyword}``.

    ``path`` is a JSON path into the request body, ``keyword`` the JSON Schema keyword that
    failed, or ``unique`` (listed twice), ``unknown_value_set``, ``context`` (the pinned context
    has no IRI for a key or class of a binding path).
    """

    def __init__(self, problems: Sequence[Mapping[str, str]]) -> None:
        super().__init__(f"{len(problems)} problem(s)")
        self.problems = [dict(problem) for problem in problems]


class ValueSetBoundError(RuntimeError):
    """A Value Set cannot be deleted while ``bindings`` bindings name it."""

    def __init__(self, vocabulary_id: str, bindings: int) -> None:
        super().__init__(vocabulary_id)
        self.vocabulary_id = vocabulary_id
        self.bindings = bindings


class ImportFilesError(ValueError):
    """The uploaded files cannot be imported; ``problems`` are the loader's lines."""

    def __init__(self, problems: Sequence[str]) -> None:
        super().__init__(f"{len(problems)} problem(s)")
        self.problems = list(problems)


# --- validation ---------------------------------------------------------------------------------

_validator: Draft202012Validator | None = None


def _schema() -> Draft202012Validator:
    global _validator
    if _validator is None:
        _validator = load_schema(SCHEMA_PATH)
    return _validator


def _schema_problems(document: Mapping[str, Any], prefix: str, path: str) -> list[dict[str, str]]:
    """Schema problems of ``document``, their paths rewritten from ``prefix`` to ``path``."""
    problems = []
    for error in sorted(_schema().iter_errors(document), key=lambda e: e.json_path):
        where = error.json_path
        where = path + where[len(prefix) :] if where.startswith(prefix) else where
        problems.append({"path": where, "keyword": str(error.validator)})
    return problems


def check_value_set(value_set: ValueSetDef) -> None:
    """Raise ``VocabWriteError`` unless ``value_set`` is a valid Value Set file entry."""
    data = value_set_yaml(value_set)
    problems = _schema_problems({"value_sets": [data]}, "$.value_sets[0]", "$")
    seen: set[str] = set()
    for index, term in enumerate(value_set.terms):
        if term.uri in seen:
            problems.append({"path": f"$.terms[{index}].uri", "keyword": "unique"})
        seen.add(term.uri)
    if problems:
        raise VocabWriteError(problems)


def _path_problems(binding: BindingDef, context_version: int) -> bool:
    """Whether the pinned context lacks an IRI for the binding's class or a key or filter."""
    if class_iri(binding.entity_class, context_version) is None:
        return True
    try:
        segments = parse_path(binding.property_path)
    except PathSyntaxError:
        return True
    parent: str | None = binding.entity_class
    try:
        for segment in segments:
            predicate_iri(segment.key, parent, context_version)
            if segment.type_filter is not None:
                if class_iri(segment.type_filter, context_version) is None:
                    return True
            parent = segment.type_filter
    except ShapesGenerationError:
        return True
    return False


_BINDING_KEYS: Final = {
    ".class": ".entity_class",
    ".path": ".property_path",
    ".value_set": ".vocabulary_id",
}
"""File keys of a binding → the request body's."""


def check_bindings(
    bindings: Sequence[BindingDef], known_ids: Iterable[str], context_version: int
) -> None:
    """Raise ``VocabWriteError`` unless every binding is valid (see the module docstring)."""
    known = set(known_ids)
    problems: list[dict[str, str]] = []
    seen: set[tuple[str, str, str]] = set()
    for index, binding in enumerate(bindings):
        here = f"$[{index}]"
        found = _schema_problems({"bindings": [binding_yaml(binding)]}, "$.bindings[0]", here)
        for problem in found:
            for old, new in _BINDING_KEYS.items():
                if problem["path"] == here + old:
                    problem["path"] = here + new
        problems.extend(found)
        if binding.key in seen:
            problems.append({"path": here, "keyword": "unique"})
        seen.add(binding.key)
        if binding.vocabulary_id not in known:
            problems.append({"path": f"{here}.vocabulary_id", "keyword": "unknown_value_set"})
        if not found and _path_problems(binding, context_version):
            problems.append({"path": f"{here}.property_path", "keyword": "context"})
    if problems:
        raise VocabWriteError(problems)


# --- conversions --------------------------------------------------------------------------------


def _term_def(body: TermBody) -> TermDef:
    return TermDef(
        uri=body.uri,
        label=body.label,
        scope_note=body.scope_note,
        is_default=body.is_default,
        deprecated=body.deprecated,
        flags=body.flags,
    )


def _binding_def(body: BindingBody) -> BindingDef:
    return BindingDef(
        entity_class=body.entity_class,
        property_path=body.property_path,
        vocabulary_id=body.vocabulary_id,
        enforcement=Enforcement(body.enforcement) if body.enforcement is not None else None,
    )


def _binding_body(binding: BindingDef) -> BindingBody:
    return BindingBody(
        entity_class=binding.entity_class,
        property_path=binding.property_path,
        vocabulary_id=binding.vocabulary_id,
        enforcement=binding.enforcement.value if binding.enforcement is not None else None,
    )


def _rule(body: RuleBody | None) -> dict[str, list[str]] | None:
    if body is None:
        return None
    return {key: list(getattr(body, key)) for key in RULE_KEYS}


async def _current(session: AsyncSession, vocabulary_id: str) -> ValueSetDef | None:
    found = (await read_registry(session, [vocabulary_id])).value_sets
    return found[0] if found else None


def _audit_value(value_set: ValueSetDef | None) -> dict[str, Any] | None:
    return value_set_yaml(value_set) if value_set is not None else None


# --- reads --------------------------------------------------------------------------------------


async def get_value_set(
    session: AsyncSession, vocabulary_id: str, label_language: str
) -> AdminValueSet:
    """The stored definition of a Value Set; raises ``UnknownVocabularyError``."""
    session.expire_all()  # rows this session wrote with Core statements are re-read
    config = await read_registry(session, [vocabulary_id])
    if not config.value_sets:
        raise UnknownVocabularyError(vocabulary_id)
    value_set = config.value_sets[0]
    row = await session.get(Vocabulary, vocabulary_id, populate_existing=True)
    assert row is not None
    bundle = await get_bundle(session, label_language)
    listed = next((v for v in bundle.vocabularies if v.id == vocabulary_id), None)
    labels = {term.uri: term.default_label for term in listed.terms} if listed else {}
    members = await session.scalar(
        select(func.count())
        .select_from(VocabularyMembership)
        .where(VocabularyMembership.vocabulary_id == vocabulary_id)
    )
    return AdminValueSet(
        id=value_set.id,
        version=value_set.version,
        label=value_set.label,
        scope_note=value_set.scope_note,
        mode=value_set.mode.value,
        enforcement=value_set.enforcement.value,
        rule=RuleBody(**value_set.rule) if value_set.rule is not None else None,
        terms=[
            AdminTerm(
                uri=term.uri,
                label=term.label,
                scope_note=term.scope_note,
                is_default=term.is_default,
                deprecated=term.deprecated,
                flags=term.flags,
                default_label=labels.get(term.uri, term.uri),
            )
            for term in value_set.terms
        ],
        bindings=[_binding_body(binding) for binding in config.bindings],
        members=members or 0,
        updated_at=row.updated_at,
    )


def build_usage_query(uris: Sequence[str]) -> str:
    """``SELECT ?uri (COUNT(?s) AS ?n)`` over the default graph for ``uris`` (each via ``iri``)."""
    in_default_graph = GraphPattern(graph_name=iri(DEFAULT_GRAPH))
    where = GraphPattern().add_value(Values([iri(uri) for uri in uris], "?uri"))
    where.add_nested_graph_pattern(in_default_graph.add_triples(Triple("?s", "?p", "?uri")))
    query = SelectQuery().add_variables(["?uri", "(COUNT(?s) AS ?n)"]).set_where_pattern(where)
    return query.add_group_by(GroupBy(["?uri"])).get_text()


async def term_usage(
    session: AsyncSession, vocabulary_id: str, qlever: QLeverClient | None
) -> list[TermUsage]:
    """How often published records use each term, in term order (see the module docstring).

    With ``qlever``, ``session`` must have nothing uncommitted: it is rolled back before QLever is
    asked. Raises ``UnknownVocabularyError``, and ``QLeverError`` if QLever fails.
    """
    value_set = await _current(session, vocabulary_id)
    if value_set is None:
        raise UnknownVocabularyError(vocabulary_id)
    uris = [term.uri for term in value_set.terms]
    counts: dict[str, int] = {}
    if qlever is not None:
        await release_connection(session)
        for start in range(0, len(uris), USAGE_CHUNK):
            for row in await qlever.query(build_usage_query(uris[start : start + USAGE_CHUNK])):
                uri, n = row.get("uri"), row.get("n")
                if isinstance(uri, str) and isinstance(n, int):
                    counts[uri] = n
    elif uris:
        rows = await session.execute(
            select(EntityLabel.uri, EntityLabel.usage_count).where(
                EntityLabel.uri == any_(bindparam("uris", uris, type_=_ARRAY))
            )
        )
        counts = {uri: count for uri, count in rows}
    return [TermUsage(uri=uri, count=counts.get(uri, 0)) for uri in uris]


async def export_zip(session: AsyncSession) -> bytes:
    """The registry as Value Set files and ``_schema.json`` in a zip archive."""
    config = await read_registry(session)
    buffer = io.BytesIO()
    with tempfile.TemporaryDirectory(prefix="lae-vocab-export-") as directory:
        root = Path(directory)
        written = write_vocab_dir(config, root)
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
            for path in [*written, root / SCHEMA_FILE]:
                archive.write(path, path.name)
    return buffer.getvalue()


# --- writes -------------------------------------------------------------------------------------


async def _refresh_enumerated(session: AsyncSession, value_set: ValueSetDef) -> None:
    if value_set.mode is VocabularyMode.ENUMERATED:
        await refresh_membership(session, value_set.id)


async def put_value_set(
    session: AsyncSession, vocabulary_id: str, body: ValueSetBody, actor_id: UUID | None
) -> bool:
    """Create or update a Value Set's definition; return whether anything changed.

    Raises ``VocabWriteError``.
    """
    before = await _current(session, vocabulary_id)
    if body.terms is not None:
        terms = tuple(_term_def(term) for term in body.terms)
    else:
        terms = before.terms if before is not None else ()
    after = ValueSetDef(
        id=vocabulary_id,
        version=before.version if before is not None else 1,
        label=body.label,
        scope_note=body.scope_note,
        mode=VocabularyMode(body.mode),
        enforcement=Enforcement(body.enforcement),
        rule=_rule(body.rule),
        terms=terms,
    )
    check_value_set(after)
    if after == before:
        return False
    if before is not None:
        after = replace(after, version=before.version + 1)
    await write_value_set(session, after, actor_id)
    await _refresh_enumerated(session, after)
    await write_admin_audit(
        session,
        actor_id=actor_id,
        action="vocab.update",
        target=vocabulary_id,
        before=_audit_value(before),
        after=_audit_value(after),
    )
    return True


async def put_terms(
    session: AsyncSession, vocabulary_id: str, terms: Sequence[TermBody], actor_id: UUID | None
) -> bool:
    """Replace a Value Set's ordered terms; return whether anything changed.

    Raises ``UnknownVocabularyError`` and ``VocabWriteError``.
    """
    before = await _current(session, vocabulary_id)
    if before is None:
        raise UnknownVocabularyError(vocabulary_id)
    after = replace(before, terms=tuple(_term_def(term) for term in terms))
    check_value_set(after)
    if after == before:
        return False
    after = replace(after, version=before.version + 1)
    await write_value_set(session, after, actor_id)
    await _refresh_enumerated(session, after)
    await write_admin_audit(
        session,
        actor_id=actor_id,
        action="vocab.terms",
        target=vocabulary_id,
        before=value_set_yaml(before).get("terms", []),
        after=value_set_yaml(after).get("terms", []),
    )
    return True


async def delete_value_set(
    session: AsyncSession, vocabulary_id: str, actor_id: UUID | None
) -> None:
    """Delete a Value Set no binding names; raises ``UnknownVocabularyError`` and
    ``ValueSetBoundError``."""
    locked = await session.scalar(
        select(Vocabulary.id).where(Vocabulary.id == vocabulary_id).with_for_update()
    )
    if locked is None:
        raise UnknownVocabularyError(vocabulary_id)
    bound = await session.scalar(
        select(func.count())
        .select_from(SlotVocabularyBinding)
        .where(SlotVocabularyBinding.vocabulary_id == vocabulary_id)
    )
    if bound:
        raise ValueSetBoundError(vocabulary_id, bound)
    before = await _current(session, vocabulary_id)
    await write_members(session, vocabulary_id, [])
    await session.execute(delete(Vocabulary).where(Vocabulary.id == vocabulary_id))
    await write_admin_audit(
        session,
        actor_id=actor_id,
        action="vocab.delete",
        target=vocabulary_id,
        before=_audit_value(before),
    )


async def put_bindings(
    session: AsyncSession,
    bindings: Sequence[BindingBody],
    actor_id: UUID | None,
    context_version: int,
) -> list[BindingBody]:
    """Replace every binding; return the stored list (by class, path, Value Set).

    Raises ``VocabWriteError``.
    """
    await session.execute(text("LOCK TABLE slot_vocabulary_bindings IN SHARE ROW EXCLUSIVE MODE"))
    wanted = [_binding_def(body) for body in bindings]
    known = await session.scalars(select(Vocabulary.id))
    check_bindings(wanted, known, context_version)
    rows = {
        (row.entity_class, row.property_path, row.vocabulary_id): row
        for row in await session.scalars(select(SlotVocabularyBinding))
    }
    before = sorted(
        (
            BindingDef(*key, enforcement=Enforcement(row.enforcement) if row.enforcement else None)
            for key, row in rows.items()
        ),
        key=lambda b: b.key,
    )
    touched: set[str] = set()
    keys = {binding.key for binding in wanted}
    for key, stored in rows.items():
        if key not in keys:
            await session.delete(stored)
            touched.add(key[2])
    for binding in wanted:
        found = rows.get(binding.key)
        if found is None:
            session.add(
                SlotVocabularyBinding(
                    entity_class=binding.entity_class,
                    property_path=binding.property_path,
                    vocabulary_id=binding.vocabulary_id,
                    enforcement=binding.enforcement,
                )
            )
            touched.add(binding.vocabulary_id)
        elif found.enforcement != binding.enforcement:
            found.enforcement = binding.enforcement
            touched.add(binding.vocabulary_id)
    await session.flush()
    after = sorted(wanted, key=lambda b: b.key)
    if touched:
        await session.execute(
            update(Vocabulary)
            .where(Vocabulary.id.in_(sorted(touched)))
            .values(updated_at=func.clock_timestamp(), updated_by=actor_id)
        )
        await write_admin_audit(
            session,
            actor_id=actor_id,
            action="vocab.bindings",
            target="bindings",
            before=[binding_yaml(binding) for binding in before],
            after=[binding_yaml(binding) for binding in after],
        )
    return [_binding_body(binding) for binding in after]


async def refresh(
    session: AsyncSession,
    vocabulary_id: str,
    qlever: QLeverClient | None,
    actor_id: UUID | None,
    context_version: int,
) -> int:
    """``refresh_membership`` with QLever when configured; return the member count.

    ``session`` must have nothing uncommitted: it is rolled back before QLever is asked.

    Raises ``UnknownVocabularyError``, and ``QLeverError`` if QLever fails.
    """
    before = await session.scalar(
        select(func.count())
        .select_from(VocabularyMembership)
        .where(VocabularyMembership.vocabulary_id == vocabulary_id)
    )
    count = await refresh_membership(
        session, vocabulary_id, qlever=qlever, context_version=context_version, release=True
    )
    await write_admin_audit(
        session,
        actor_id=actor_id,
        action="vocab.refresh",
        target=vocabulary_id,
        before={"members": before or 0},
        after={"members": count, "qlever": qlever is not None},
    )
    return count


def _uploaded_yaml(files: Sequence[tuple[str, bytes]]) -> list[tuple[str, bytes]]:
    """``(file name, content)`` of every YAML file uploaded, or packed in an uploaded zip."""
    found: list[tuple[str, bytes]] = []
    problems: list[str] = []
    total = 0
    for name, content in files:
        base = PurePosixPath(name.replace("\\", "/")).name
        lowered = base.lower()
        if lowered.endswith(ZIP_SUFFIX):
            try:
                with zipfile.ZipFile(io.BytesIO(content)) as archive:
                    for member in archive.infolist():
                        inner = PurePosixPath(member.filename).name
                        if member.is_dir() or not inner.lower().endswith(YAML_SUFFIXES):
                            continue
                        total += member.file_size  # checked before anything is unpacked
                        if total > MAX_IMPORT_BYTES:
                            break
                        found.append((inner, archive.read(member)))
            except zipfile.BadZipFile:
                problems.append(f"{base}: not a zip archive")
        elif lowered.endswith(YAML_SUFFIXES):
            total += len(content)
            found.append((base, content))
        else:
            problems.append(f"{base}: unexpected file; Value Set files are *.yaml")
    if total > MAX_IMPORT_BYTES:
        problems.append(f"the files hold more than {MAX_IMPORT_BYTES} bytes")
    names = [name.rsplit(".", 1)[0] for name, _ in found]
    for name in sorted({name for name in names if names.count(name) > 1}):
        problems.append(f"{name}{FILE_SUFFIX}: uploaded twice")
    if not found and not problems:
        problems.append("no *.yaml file was uploaded")
    if problems:
        raise ImportFilesError(problems)
    return found


async def import_files(
    session: AsyncSession, files: Sequence[tuple[str, bytes]], actor_id: UUID | None
) -> ImportSummary:
    """``load_from_yaml`` over the uploaded files; raises ``ImportFilesError`` and
    ``lae.vocab.loader.VocabConfigError``."""
    found = _uploaded_yaml(files)
    with tempfile.TemporaryDirectory(prefix="lae-vocab-import-") as directory:
        root = Path(directory)
        for name, content in found:
            (root / (name.rsplit(".", 1)[0] + FILE_SUFFIX)).write_bytes(content)
        summary = await load_from_yaml(session, root, updated_by=actor_id)
    await write_admin_audit(
        session,
        actor_id=actor_id,
        action="vocab.import",
        target="registry",
        after=summary.as_json(),
    )
    return summary


# --- the generated shapes -----------------------------------------------------------------------


async def render_shapes(session: AsyncSession, context_version: int) -> str:
    """The Turtle of the registry's Value Set policy as this transaction sees it.

    Raises ``VocabWriteError`` (keyword ``context``) when a binding cannot be expressed.
    """
    session.expire_all()  # rows this session wrote with Core statements are re-read
    bundle = await build_bundle(session, await registry_version(session), "en")
    try:
        shapes, _ = await render_vocab_shapes(session, bundle, context_version)
    except ShapesGenerationError as error:
        raise VocabWriteError([{"path": "$", "keyword": "context"}]) from error
    return shapes
