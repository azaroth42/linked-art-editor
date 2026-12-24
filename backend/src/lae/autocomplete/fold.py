"""Folding of names and of typed text: one function for the writer and the query (contract §2.2).

``fold_words`` reduces a text to words of letters, digits and marks, without case, accents,
modifier letters or punctuation. The names tables hold folded text only and no SQL folds, so a
search compares like with like by construction.

**Changing a rule** changes what is stored for every name: raise ``FOLD_VERSION`` with it. The
endpoint then answers 503 until ``lae autocomplete build`` has rebuilt the tables from the names
as written, which ``autocomplete_entities.names`` keeps. The words faceted search has in the QLever
index are folded with the same rules (``fold_text``, ``lae.rdf.search_form``): that index is
outdated too until it is rebuilt.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Sequence
from typing import Final

FOLD_VERSION: Final = 1
"""Version of the rules below, stored in ``sync_state.autocomplete``."""

MAX_NAME_CHARS: Final = 2_000
"""Characters of the original text that are read; the rest is cut before folding."""
MAX_WORDS: Final = 64
"""Words kept, of a name and of a query."""
MAX_WORD_CHARS: Final = 64
MAX_KEY_CHARS: Final = 256
"""Characters of a name key that are stored (the callers of ``name_key`` cut it): at most 1,024
bytes, far below the 2,704 a B-tree entry can hold (issue #302)."""

_ASCII_WORD: Final = re.compile("[0-9a-z]+")

_LETTERS: Final = str.maketrans(
    {
        "ø": "o",
        "ł": "l",
        "đ": "d",
        "ð": "d",
        "þ": "th",
        "æ": "ae",
        "œ": "oe",
        "ħ": "h",
        "ı": "i",
        "ŧ": "t",
    }
)
"""Letters that have no decomposition, read as plain ones."""


class _Characters(dict[int, str]):
    """``str.translate`` table: a character is kept, deleted (``""``) or separates words (space).

    Filled as characters are met, so each is looked up in ``unicodedata`` once per process.
    """

    def __missing__(self, code: int) -> str:
        char = chr(code)
        category = unicodedata.category(char)
        if unicodedata.combining(char) or category == "Cf" or 0x02B0 <= code <= 0x02FF:
            kept = ""
        elif category[0] in "LNM":
            kept = char
        else:
            kept = " "
        self[code] = kept
        return kept


_CHARACTERS: Final = _Characters()


def _fold_any(text: str) -> list[str]:
    """The rules for any text (already cut), without the limits on words."""
    folded = unicodedata.normalize("NFKD", text).casefold().translate(_LETTERS)
    return unicodedata.normalize("NFKD", folded).translate(_CHARACTERS).split()


def _fold_ascii(text: str) -> list[str]:
    """``_fold_any`` for ASCII text, about ten times faster."""
    return _ASCII_WORD.findall(text.lower())


def fold_text(text: str) -> list[str]:
    """``fold_words`` of a text of any length: without the limits on characters and words (a word
    is still cut to ``MAX_WORD_CHARS``). Faceted search folds with it (``lae.rdf.search_form``)."""
    words = _fold_ascii(text) if text.isascii() else _fold_any(text)
    return [word[:MAX_WORD_CHARS] for word in words]


def fold_words(text: str) -> list[str]:
    """The folded words of ``text``, in order: letters, digits and marks only (module docstring)."""
    return fold_text(text[:MAX_NAME_CHARS])[:MAX_WORDS]


def name_key(words: Sequence[str]) -> str:
    """The words of a name as one string, for "starts with"; the caller cuts it."""
    return " ".join(words)
