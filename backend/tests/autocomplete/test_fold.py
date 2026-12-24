"""Folding: one function for the stored names and the typed text (contract 2.20c §2.2)."""

from __future__ import annotations

import unicodedata

import pytest
from hypothesis import given
from hypothesis import strategies as st

from lae.autocomplete.fold import (
    MAX_KEY_CHARS,
    MAX_NAME_CHARS,
    MAX_WORD_CHARS,
    MAX_WORDS,
    _fold_any,
    _fold_ascii,
    fold_text,
    fold_words,
    name_key,
)

TABLE = [
    ("van-Gogh, Vincent", ["van", "gogh", "vincent"]),
    ("O'Keeffe", ["o", "keeffe"]),
    ("O’Keeffe", ["o", "keeffe"]),
    ("Aíyina", ["aiyina"]),
    ("Łódź", ["lodz"]),
    ("Søren", ["soren"]),
    ("Straße", ["strasse"]),
    ("Æthelstan Þórr", ["aethelstan", "thorr"]),
    ("İstanbul ısı", ["istanbul", "isi"]),
    ("ʿAbd al-Raḥmān", ["abd", "al", "rahman"]),
    ("Hawaiʻi", ["hawaii"]),
    ("ΟΔΥΣΣΕΎΣ", ["οδυσσευσ"]),
    ("Ёлкин", ["елкин"]),
    ("हिन्दी", ["हिनदी"]),
    ("ガ", ["カ"]),
    ("ｶﾞ", ["カ"]),
    ("김", ["\u1100\u1175\u11b7"]),
    ("北京故宮博物院", ["北京故宮博物院"]),
    ("ﬁn ½ №5", ["fin", "1", "2", "no5"]),
    ("snake_case 100%", ["snake", "case", "100"]),
    ("C++", ["c"]),
    ("---", []),
    ("", []),
]

TEXT = st.text(max_size=80) | st.text(
    alphabet=st.sampled_from("aZé'\"\\%_&|!:*~()<>- \t\n.,;0٣ßİıøŁʿ\u0301\u200dガ김हि北½ﬁ"),
    max_size=60,
)


@pytest.mark.parametrize(("text", "words"), TABLE)
def test_fold_table(text: str, words: list[str]) -> None:
    assert fold_words(text) == words


@given(TEXT)
def test_fold_is_idempotent(text: str) -> None:
    words = fold_words(text)
    if len(words) < MAX_WORDS and all(len(word) < MAX_WORD_CHARS for word in words):
        assert fold_words(name_key(words)) == words


@given(st.text(alphabet=st.characters(max_codepoint=127), max_size=200))
def test_the_ascii_path_agrees(text: str) -> None:
    assert _fold_ascii(text) == _fold_any(text)


@given(TEXT)
def test_folded_words_are_safe(text: str) -> None:
    """Only letters, numbers and marks: nothing that is special in a tsquery or a pattern."""
    for word in fold_words(text):
        assert word
        assert all(unicodedata.category(char)[0] in "LNM" for char in word)


@pytest.mark.parametrize(
    "text",
    ["é" * 1_540, "a" * 10_000, "word " * 5_000, "北" * 300, "ﷺ" * 2_000, "x " * 3_000],
    ids=["3080 bytes", "long word", "5000 words", "cjk", "expands", "short words"],
)
def test_limits(text: str) -> None:
    words = fold_words(text)
    assert 0 < len(words) <= MAX_WORDS
    assert max(map(len, words)) <= MAX_WORD_CHARS
    assert fold_words(text[:MAX_NAME_CHARS]) == words
    assert len(name_key(words)[:MAX_KEY_CHARS].encode()) <= 4 * MAX_KEY_CHARS


@given(TEXT)
def test_fold_text_is_fold_words_without_its_limits(text: str) -> None:
    """Contract 2.20d test 6: the words of the search triples are folded with the same rules."""
    whole = fold_text(text)
    assert fold_words(text) == fold_text(text[:MAX_NAME_CHARS])[:MAX_WORDS]
    if len(text) <= MAX_NAME_CHARS:
        assert whole[:MAX_WORDS] == fold_words(text)
    assert all(word and len(word) <= MAX_WORD_CHARS for word in whole)


@pytest.mark.parametrize("word", ["word", "\u00e9t\u00e9"], ids=["ascii", "any"])
def test_fold_text_keeps_every_word_of_a_long_text(word: str) -> None:
    text = " ".join(f"{word}{i}" for i in range(10_000))
    folded = fold_words(word)[0]
    assert fold_text(text) == [f"{folded}{i}" for i in range(10_000)]
