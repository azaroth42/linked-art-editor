"""The one order of languages texts are chosen in (contract 1.19c §2.1, ADR-0082).

The languages the reader asks for, then a text with no language (``und``), then English, then
whatever there is. ``language_order`` gives it as language ranges for ``match_label`` and
``resolve_label`` (``lae.labels.transclude``), which take the default label after the last. It
chooses among what ``entity_labels.labels`` holds, which is a record's Primary Names when it has
any (``lae.labels.extract``): Primary Names first, then the language among them.

Pure functions, and the only code that builds such a list: requests go through
``lae.api.deps.locale_chain``. The browser has the same functions in
``frontend/src/crdt/languageOrder.ts``; both run ``tests/labels/data/language_order_cases.json``.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from typing import Final, NamedTuple

from lae.labels.langtags import UNDETERMINED, normalize_tag, primary_language

ENGLISH: Final = "en"
"""What a reader is shown before a text in any other language."""


class Asked(NamedTuple):
    """The languages a reader asks for."""

    ranges: tuple[str, ...]
    """In canonical case, best first, no repeats, never ``und``."""
    chosen: bool
    """True: the user's stored list (or one tag named in a request); False: a browser's list."""


def asked_for(tags: Iterable[str], *, chosen: bool) -> Asked:
    """``tags`` as ``Asked``: in canonical case, without malformed ones, repeats and ``und``."""
    found = dict.fromkeys(tag for given in tags if (tag := normalize_tag(given)) is not None)
    found.pop(UNDETERMINED, None)
    return Asked(tuple(found), chosen)


def _shorter(tag: str) -> list[str]:
    """The shorter forms of ``tag``, longest first; none ends in a one-character subtag (RFC 4647
    §3.4)."""
    subtags = tag.split("-")
    lengths = range(len(subtags) - 1, 0, -1)
    return ["-".join(subtags[:end]) for end in lengths if len(subtags[end - 1]) > 1]


def widen(ranges: Sequence[str]) -> list[str]:
    """Each of ``ranges`` followed by its shorter forms, without repeats. A shorter form that a
    later range equals or begins with follows that one: ``en-GB en-US`` gives ``en-GB en-US en``."""
    result: list[str] = []
    for index, tag in enumerate(ranges):
        later = ranges[index + 1 :]
        for form in (tag, *_shorter(tag)):
            waits = form != tag and any(
                other == form or other.startswith(f"{form}-") for other in later
            )
            if form not in result and not waits:
                result.append(form)
    return result


def _is_english(tag: str) -> bool:
    return primary_language(tag) == ENGLISH


def language_order(asked: Asked, label_language: str) -> list[str]:
    """The ranges to choose a text by, best first: the reader's, ``und``, English.

    English after another language is how a browser's list usually ends, not the language of its
    user, so there it goes after ``und``; in a list the user made it stays where they put it.
    A reader who asks for nothing gets ``label_language`` (``Settings.label_language``).
    """
    theirs: Sequence[str] = asked.ranges
    backstop: Sequence[str] = ()
    if not theirs:
        theirs = (label_language,)
    elif not asked.chosen and not _is_english(theirs[0]):
        backstop = [tag for tag in theirs if _is_english(tag)]
        theirs = [tag for tag in theirs if not _is_english(tag)]
    return list(dict.fromkeys((*widen(theirs), UNDETERMINED, *widen(backstop), ENGLISH)))
