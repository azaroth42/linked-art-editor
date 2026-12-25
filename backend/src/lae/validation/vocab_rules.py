"""Value Set enforcement: the validation rules compiled from slot bindings (Phase 2 Step 2.2).

``compile_bindings(bundle)`` turns the registry (the ``VocabBundle`` of ``lae.vocab.service``)
into one ``Rule`` per ``(entity_class, property_path)``, covering every Value Set bound there.
Several Value Sets may share a path: Gender, Occupation and Nationality all bind to ``Person``
``classified_as`` (spec §7.2). For each value at the path (each object there with a string
``id``) a rule decides:

1. **Member.** If any Value Set bound on the path contains the URI, it is fine. An enumerated set
   contains its terms; a rule set contains its ``vocabulary_membership`` rows (looked up for the
   document's references by ``load_vocab_members``) and its pinned terms. A set contains a value
   if it contains any address the value stands for (``lae.vocab.equivalents``): a local copy of
   a term is that term (contract 1.19c §3).
2. **Claim.** Otherwise the bindings that *claim* the value are found. On a path where every
   binding claims every value (``Rule.claims_all``, below), every binding claims it. Otherwise a
   ``rule`` Value Set claims a value whose metatypes meet its ``rule.metatype_uris``: a concept
   typed as a Nationality is claimed by ``vocab:nationality`` even when it is outside that set's
   ``broader_roots``. The metatypes of a value are its ``entity_labels.metatype_uris`` (which
   hold the metatypes records state inline, ADR-0032) together with those the validated document
   itself states inline on the reference (``lae.vocab.metatypes.inline_metatypes``), so a
   draft's new inline typing counts before it is published. Here too every address counts, of
   the value and of each metatype (``lae.vocab.facts``).
3. **Unclaimed.** No claiming binding: no diagnostic. The editor shows the value under Other
   Classifications (decision C5).
4. **Claimed.** ``LAE-VOCAB-002`` at the value, its severity from the strictest claiming binding
   (``strict`` → violation, ``extensible`` → warning, ``advisory`` → info), with params
   ``vocabulary_id`` (that binding's Value Set), ``uri`` and ``path`` (the binding path).

**Every binding claims every value** on a path (ADR-0048) when

- the path has a **single binding**: exactly one Value Set is bound, for the record class, on
  the path or on any path that overlaps it (``paths_overlap``: the same keys, segment by
  segment, with class filters that are equal or absent on one side, so ``made_of`` and
  ``made_of[Material]`` overlap, ``identified_by[Name]`` and ``identified_by[Identifier]`` do
  not); the set's mode and metatypes do not matter (``made_of``, bound only to the class-only
  ``vocab:material``, flags a Material outside the membership and a ``Type`` alike); or
- every binding on the path is ``enumerated`` (a single-purpose path such as
  ``identified_by[Name].classified_as``).

So a strict Gender binding never flags an Occupation on the same ``classified_as`` array, while a
single-binding path checks every value at it. The editor's cards route values the same way
(``routeClassification``, ``frontend/src/vocab/useVocabBundle.ts``).

A binding's effective enforcement is its own, else its Value Set's (``BundleBinding``). Rules are
recompiled when the registry version (``max(vocabularies.updated_at)`` with the number of Value
Sets, the bundle's cache key) changes; ``current_rules`` keeps one compiled set per process.
``validate_vocab`` is a pure function of the document, the rules and the looked-up facts, so it
runs where the other rules run (``lae.validation.engine``, also in pool workers).

The same policy is written as SHACL for RDF and MCP consumers by ``lae.vocab.shapes``
(``profiles/shapes/_generated_vocab.ttl``).
"""

from __future__ import annotations

from collections.abc import Collection, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Final, Literal

from sqlalchemy import Text, any_, bindparam, select
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.ext.asyncio import AsyncSession

from lae.db.models import VocabularyMembership
from lae.profiles.paths import PathSegment, parse_path
from lae.validation.diagnostics import Diagnostic, Severity, child, diagnostic
from lae.vocab.equivalents import Equivalents, addresses, concept_key
from lae.vocab.facts import ByAddress, all_spellings, held_of, metatype_keys

if TYPE_CHECKING:
    from lae.vocab.service import VocabBundle

VOCAB_NOT_IN_VALUE_SET: Final = "LAE-VOCAB-002"
"""A value at a bound path is in none of the path's Value Sets and a binding claims it."""

VOCAB_RULE_CODES: Final = (VOCAB_NOT_IN_VALUE_SET,)
"""Every code this module emits."""

Enforcement = Literal["strict", "extensible", "advisory"]

SEVERITY_BY_ENFORCEMENT: Final[Mapping[str, Severity]] = {
    "strict": "violation",
    "extensible": "warning",
    "advisory": "info",
}
STRICTNESS: Final[Mapping[str, int]] = {"strict": 0, "extensible": 1, "advisory": 2}
"""Lower is stricter."""


@dataclass(frozen=True, slots=True)
class BoundValueSet:
    """One Value Set bound on a rule's path, with what the rule needs to know about it."""

    vocabulary_id: str
    mode: Literal["enumerated", "rule"]
    enforcement: Enforcement
    """The binding's effective enforcement."""
    terms: frozenset[str]
    """All terms of an enumerated set; the pinned terms of a rule set (always members)."""
    metatypes: frozenset[str]
    """``rule.metatype_uris`` of a rule set (empty for an enumerated one)."""
    term_keys: frozenset[str] = field(init=False)
    """The ``concept_key`` of each of ``terms``: what values are compared with."""
    metatype_keys: frozenset[str] = field(init=False)
    """The ``concept_key`` of each of ``metatypes``."""

    def __post_init__(self) -> None:
        object.__setattr__(self, "term_keys", frozenset(map(concept_key, self.terms)))
        object.__setattr__(self, "metatype_keys", frozenset(map(concept_key, self.metatypes)))

    def contains(self, keys: Collection[str], members: Collection[str]) -> bool:
        """Whether a value with the addresses ``keys`` is in the set; ``members`` are the rule
        sets that list one of them."""
        return not self.term_keys.isdisjoint(keys) or (
            self.mode == "rule" and self.vocabulary_id in members
        )


@dataclass(frozen=True, slots=True)
class Rule:
    """Value Set enforcement for one ``(entity_class, property_path)`` and all its bindings."""

    entity_class: str
    property_path: str
    segments: tuple[PathSegment, ...]
    value_sets: tuple[BoundValueSet, ...]
    """Sorted by Value Set id."""
    single_binding: bool = False
    """One Value Set is bound on the path and on every path of the class that overlaps it."""

    @property
    def all_enumerated(self) -> bool:
        """Every binding on the path is enumerated."""
        return all(value_set.mode == "enumerated" for value_set in self.value_sets)

    @property
    def claims_all(self) -> bool:
        """Every binding claims every value at the path: a single binding, or all enumerated."""
        return self.single_binding or self.all_enumerated

    def applies_to(self, document: Mapping[str, Any]) -> bool:
        """Whether the document is a record of the rule's class."""
        return document.get("type") == self.entity_class

    def values(self, document: Mapping[str, Any]) -> Iterator[tuple[str, Mapping[str, Any]]]:
        """``(JSON Pointer, reference)`` of every value at the path with a string ``id``."""
        current: list[tuple[Any, str]] = [(document, "")]
        for segment in self.segments:
            following: list[tuple[Any, str]] = []
            for value, pointer in current:
                if not isinstance(value, Mapping) or segment.key not in value:
                    continue
                held, below = value[segment.key], child(pointer, segment.key)
                items = (
                    [(item, child(below, index)) for index, item in enumerate(held)]
                    if isinstance(held, list)
                    else [(held, below)]
                )
                following.extend(
                    (item, where)
                    for item, where in items
                    if segment.type_filter is None
                    or (isinstance(item, Mapping) and item.get("type") == segment.type_filter)
                )
            current = following
        for value, pointer in current:
            if isinstance(value, Mapping) and isinstance(value.get("id"), str):
                yield pointer, value

    def claiming(self, metatypes: Collection[str]) -> list[BoundValueSet]:
        """The Value Sets that claim a value with ``metatypes`` (their ``concept_key``s; see the
        module docstring)."""
        if self.claims_all:
            return list(self.value_sets)
        return [
            value_set
            for value_set in self.value_sets
            if value_set.mode == "rule" and not value_set.metatype_keys.isdisjoint(metatypes)
        ]

    def check(
        self,
        document: Mapping[str, Any],
        members: ByAddress,
        metatypes: ByAddress,
        known: Equivalents,
    ) -> Iterator[Diagnostic]:
        """The diagnostics of this rule for ``document`` (nothing if it is another class)."""
        if not self.applies_to(document):
            return
        for pointer, value in self.values(document):
            keys = set(addresses(value, known))
            listed = set(held_of(value, members, known))
            if any(value_set.contains(keys, listed) for value_set in self.value_sets):
                continue
            claimed = self.claiming(metatype_keys(value, metatypes, known))
            if not claimed:
                continue
            strictest = min(claimed, key=lambda v: (STRICTNESS[v.enforcement], v.vocabulary_id))
            params = {
                "vocabulary_id": strictest.vocabulary_id,
                "uri": value["id"],
                "path": self.property_path,
            }
            severity = SEVERITY_BY_ENFORCEMENT[strictest.enforcement]
            yield diagnostic(VOCAB_NOT_IN_VALUE_SET, pointer, severity, params)


def paths_overlap(first: Sequence[PathSegment], second: Sequence[PathSegment]) -> bool:
    """Whether two paths of one record class can reach the same value: the same keys, segment by
    segment, with class filters that are equal or absent on one side."""
    return len(first) == len(second) and all(
        a.key == b.key
        and (a.type_filter is None or b.type_filter is None or a.type_filter == b.type_filter)
        for a, b in zip(first, second, strict=True)
    )


def compile_bindings(bundle: VocabBundle) -> list[Rule]:
    """One ``Rule`` per bound ``(entity_class, property_path)`` of the registry, sorted."""
    vocabularies = {vocabulary.id: vocabulary for vocabulary in bundle.vocabularies}
    grouped: dict[tuple[str, str], list[BoundValueSet]] = {}
    for binding in bundle.bindings:
        vocabulary = vocabularies[binding.vocabulary_id]
        grouped.setdefault((binding.entity_class, binding.property_path), []).append(
            BoundValueSet(
                vocabulary_id=vocabulary.id,
                mode=vocabulary.mode,
                enforcement=binding.effective_enforcement,
                terms=frozenset(term.uri for term in vocabulary.terms),
                metatypes=frozenset(vocabulary.rule.metatype_uris)
                if vocabulary.mode == "rule" and vocabulary.rule is not None
                else frozenset(),
            )
        )
    segments = {key: parse_path(key[1]) for key in grouped}

    def bound_ids(entity_class: str, path: str) -> set[str]:
        """The Value Sets bound for the class on ``path`` or on a path that overlaps it."""
        return {
            value_set.vocabulary_id
            for (other_class, other_path), value_sets in grouped.items()
            if other_class == entity_class
            and paths_overlap(segments[(entity_class, path)], segments[(other_class, other_path)])
            for value_set in value_sets
        }

    return [
        Rule(
            entity_class=entity_class,
            property_path=path,
            segments=segments[(entity_class, path)],
            value_sets=tuple(sorted(value_sets, key=lambda v: v.vocabulary_id)),
            single_binding=len(bound_ids(entity_class, path)) == 1,
        )
        for (entity_class, path), value_sets in sorted(grouped.items())
    ]


def rule_set_ids(rules: Collection[Rule]) -> list[str]:
    """The ids of the rule Value Sets bound anywhere (their members come from the database)."""
    return sorted(
        {
            value_set.vocabulary_id
            for rule in rules
            for value_set in rule.value_sets
            if value_set.mode == "rule"
        }
    )


def validate_vocab(
    document: Mapping[str, Any],
    rules: Collection[Rule],
    members: ByAddress,
    metatypes: ByAddress,
    known: Equivalents,
) -> list[Diagnostic]:
    """The Value Set diagnostics of a record, rule by rule.

    ``members`` maps an address to the rule Value Sets whose ``vocabulary_membership`` lists it,
    and ``metatypes`` one to its metatypes (``entity_labels`` plus what documents state inline);
    ``known`` are the equivalents of the document's references and of their metatypes.
    """
    return [item for rule in rules for item in rule.check(document, members, metatypes, known)]


# --- database side ------------------------------------------------------------------------------

_MEMBERS: Final = select(VocabularyMembership.uri, VocabularyMembership.vocabulary_id).where(
    VocabularyMembership.vocabulary_id == any_(bindparam("ids", type_=ARRAY(Text))),
    VocabularyMembership.uri == any_(bindparam("uris", type_=ARRAY(Text))),
)

_compiled: tuple[str, tuple[Rule, ...]] | None = None


def clear_rule_cache() -> None:
    """Forget the compiled rules (tests; the version check makes this unnecessary otherwise)."""
    global _compiled
    _compiled = None


async def current_rules(session: AsyncSession) -> tuple[Rule, ...]:
    """The rules of the current registry version, compiled once per version per process."""
    from lae.settings import get_settings
    from lae.vocab.service import cached_bundle

    global _compiled
    # The bundle is cached under the same key; the API builds it under the same label language.
    found = await cached_bundle(session, get_settings().label_language)
    compiled = _compiled
    if compiled is not None and compiled[0] == found.version:
        return compiled[1]
    rules = tuple(compile_bindings(found.bundle))
    _compiled = (found.version, rules)
    return rules


async def load_vocab_members(
    session: AsyncSession, rules: Collection[Rule], uris: Collection[str], known: Equivalents
) -> dict[str, frozenset[str]]:
    """Address → the bound rule Value Sets whose ``vocabulary_membership`` lists it, for every
    address one of ``uris`` stands for (one query)."""
    ids = rule_set_ids(rules)
    if not ids or not uris:
        return {}
    found: dict[str, set[str]] = {}
    asked = {"ids": ids, "uris": all_spellings(uris, known)}
    for uri, vocabulary_id in await session.execute(_MEMBERS, asked):
        found.setdefault(uri, set()).add(vocabulary_id)
    return {uri: frozenset(ids) for uri, ids in found.items()}
