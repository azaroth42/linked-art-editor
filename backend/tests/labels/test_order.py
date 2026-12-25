"""The order of languages (contract 1.19c §2.1): the cases shared with the browser, §7.2 items 4, 5
and 7, and that no other code builds one (§7.1)."""

from __future__ import annotations

import ast
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any, Final

import pytest

import lae
from lae.api.entities import description_of
from lae.labels.extract import labels_from_record
from lae.labels.order import Asked, asked_for, language_order, widen
from lae.labels.transclude import label_language, match_label, resolve_label
from lae.vocab.equivalents import NOTHING_KNOWN

SHARED: Final[dict[str, list[dict[str, Any]]]] = json.loads(
    (Path(__file__).parent / "data" / "language_order_cases.json").read_text("utf-8")
)
CASES: Final = SHARED["cases"]
PRIMARY: Final = {"id": "http://vocab.getty.edu/aat/300404670", "type": "Type"}
DESCRIPTION: Final = {"id": "http://vocab.getty.edu/aat/300435416", "type": "Type"}


def order(*tags: str, chosen: bool = False, label_language: str = "en") -> list[str]:
    return language_order(asked_for(tags, chosen=chosen), label_language)


@pytest.mark.parametrize("case", CASES, ids=[case["name"] for case in CASES])
def test_shared_cases(case: dict[str, Any]) -> None:
    asked = asked_for(case["asked"], chosen=case["chosen"])
    assert " ".join(language_order(asked, case["label_language"])) == case["order"]


@pytest.mark.parametrize("case", SHARED["labels"], ids=lambda case: case["name"])
def test_shared_choices(case: dict[str, Any]) -> None:
    assert match_label(case["labels"], case["order"].split()) == case["label"]


@pytest.mark.parametrize("case", SHARED["records"], ids=lambda case: case["name"])
def test_shared_records(case: dict[str, Any]) -> None:
    """The label of a record and its language, as ``displayLabel.ts`` gives them (#375)."""
    names = [
        text(content, tag, PRIMARY if primary else {}) for content, tag, primary in case["names"]
    ]
    chain = case["order"].split()
    labels, default = labels_from_record({"identified_by": names}, "en", NOTHING_KNOWN)
    label = resolve_label(labels, default, chain)
    assert (label, label_language(labels, label, chain)) == (case["label"], case["language"])


def test_asked_and_widen() -> None:
    assert asked_for(["fr-ca", "und", "fr-CA", "?"], chosen=True) == Asked(("fr-CA",), True)
    assert widen(["en-GB", "en-US"]) == ["en-GB", "en-US", "en"]
    assert widen([]) == []


# -- §7.2 ------------------------------------------------------------------------------------------


def text(content: str, tag: str | None, kind: dict[str, str], node: str = "Name") -> dict[str, Any]:
    language = [{"id": f"https://ex.org/{tag}", "type": "Language", "notation": tag}]
    return {
        "type": node,
        "content": content,
        "classified_as": [kind],
        "language": language if tag else [],
    }


def test_each_step_of_the_order() -> None:
    """Item 4: the winner is taken away each time."""
    names = [
        text("名前", "ja", PRIMARY),
        text("Name", "en", PRIMARY),
        text("1234", None, PRIMARY),
        text("Nom", "fr", PRIMARY),
    ]
    seen = []
    while names:
        labels, default = labels_from_record({"identified_by": names}, "en", NOTHING_KNOWN)
        seen.append(resolve_label(labels, default, order("fr-CA")))
        names = [name for name in names if name["content"] != seen[-1]]
    assert seen == ["Nom", "1234", "Name", "名前"]


def test_regions() -> None:
    """Item 5."""
    labels = {"fr-FR": "France", "fr": "français", "fr-CA": "Canada"}
    assert match_label(labels, order("fr-CA")) == "Canada"
    del labels["fr-CA"]
    assert match_label(labels, order("fr-CA")) == "français"
    del labels["fr"]
    assert match_label(labels, order("fr-CA")) == "France"
    assert match_label({"fr-CA": "Canada", "en": "x"}, order("fr")) == "Canada"


def test_no_language_is_not_the_start_of_another_tag() -> None:
    assert match_label({"und-Latn": "x", "en": "y"}, order("fr")) == "y"


def test_a_description_follows_the_order() -> None:
    """Item 7."""
    english = text("A cup.", "en", DESCRIPTION, "LinguisticObject")
    untold = text("Untold.", None, DESCRIPTION, "LinguisticObject")
    french = text("Une coupe.", "fr", DESCRIPTION, "LinguisticObject")
    chain = order("fr")
    assert description_of([english, untold], chain, NOTHING_KNOWN) == "Untold."
    assert description_of([english, untold, french], chain, NOTHING_KNOWN) == "Une coupe."
    assert description_of([english], chain, NOTHING_KNOWN) == "A cup."


# -- the guard -------------------------------------------------------------------------------------

SOURCE: Final = Path(lae.__file__).parent
DEPS: Final = "api/deps.py"
CHOOSERS: Final = {
    "match_label": 1,
    "resolve_label": 2,
    "label_language": 2,
    "resolve_labels": 1,
    "hydrate_labels": 1,
}
"""The functions that choose by an order of languages, and the position of that argument."""
ORDER_NAMES: Final = {"chain", "locale_chain"}
MAKERS: Final = {"public_chain", "language_order"}


def modules() -> Iterator[tuple[str, ast.Module]]:
    for path in sorted(SOURCE.rglob("*.py")):
        yield path.relative_to(SOURCE).as_posix(), ast.parse(path.read_text("utf-8"))


def called(node: ast.AST) -> str | None:
    if not isinstance(node, ast.Call):
        return None
    function = node.func
    return function.attr if isinstance(function, ast.Attribute) else getattr(function, "id", None)


def is_order(node: ast.expr) -> bool:
    """An order that was handed in, or one range tried alone: never a list made on the spot."""
    if isinstance(node, ast.Tuple):
        return len(node.elts) == 1 and isinstance(node.elts[0], ast.Name)
    name = node.attr if isinstance(node, ast.Attribute) else getattr(node, "id", None)
    return name in ORDER_NAMES


def problems(module: str, tree: ast.Module) -> Iterator[str]:
    """Where ``module`` reads the header, makes an order or chooses by one of its own making."""
    chooses = any(called(node) in CHOOSERS for node in ast.walk(tree))
    for node in ast.walk(tree):
        line = f"{module}:{getattr(node, 'lineno', 0)}"
        if isinstance(node, ast.Constant) and str(node.value).lower() == "accept-language":
            yield f"{line} reads Accept-Language"
        if isinstance(node, ast.ImportFrom) and node.module == "lae.labels.order":
            yield f"{line} imports the order"
        name = called(node)
        if isinstance(node, ast.Call) and name in CHOOSERS:
            position = CHOOSERS[name]
            if len(node.args) <= position or not is_order(node.args[position]):
                yield f"{line} chooses by a list of its own"
        targets = node.targets if isinstance(node, ast.Assign) else []
        if chooses and any(getattr(target, "id", None) in ORDER_NAMES for target in targets):
            if not (isinstance(node, ast.Assign) and called(node.value) in MAKERS):
                yield f"{line} makes an order"
        changed = getattr(getattr(node, "func", None), "value", None)
        if name in ("append", "insert", "extend") and getattr(changed, "id", None) == "chain":
            if chooses:
                yield f"{line} changes an order"


def test_no_other_code_makes_an_order_of_languages() -> None:
    found = [
        problem
        for module, tree in modules()
        if module not in (DEPS, "labels/order.py")
        for problem in problems(module, tree)
    ]
    assert found == []


@pytest.mark.parametrize(
    "code",
    [
        "request.headers.get('Accept-Language')",
        "from lae.labels.order import widen",
        "match_label(labels, ['fr', 'en'])",
        "match_label(labels, [*chain, 'en'])",
        "chain = [tag, *asked]\nresolve_label(labels, default, chain)",
        "chain.append('en')\nresolve_label(labels, default, chain)",
        "resolve_labels(uris, reader_languages, session)",
    ],
)
def test_the_guard_finds_one(code: str) -> None:
    assert list(problems("x.py", ast.parse(code)))


def test_the_guard_reads_the_code_there_is() -> None:
    """It would pass on an empty tree, or if the functions got other names."""
    names = [called(node) for _, tree in modules() for node in ast.walk(tree)]
    assert all(name in names for name in CHOOSERS)
    for gone in ("card_chain", "reader_languages", "labels_of", "with_locale"):
        assert gone not in names
