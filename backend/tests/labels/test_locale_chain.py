"""Where the languages of a request come from: ``lae.api.deps`` (contract 1.19c §2.1). The order
made of them is in ``test_order.py``.

They live beside the label tests because the locale chain exists for transclusion and the
Step 1.5 Verify command runs ``tests/labels``.
"""

from __future__ import annotations

from typing import Annotated, Final
from uuid import UUID

import httpx
import pytest
from fastapi import Depends, FastAPI

from lae.api import deps
from lae.api.deps import locale_chain, locale_chain_or_parameter, parse_accept_language
from lae.app import get_app_settings
from lae.auth import CurrentUser, optional_user
from lae.db.models import UserKind
from lae.settings import Settings


@pytest.mark.parametrize(
    ("header", "expected"),
    [
        (None, []),
        ("", []),
        ("fr", ["fr"]),
        ("fr-CH, fr;q=0.9, en;q=0.8, de;q=0.7, *;q=0.5", ["fr-CH", "fr", "en", "de"]),
        ("de;q=0.5, nl, en-GB;q=0.8", ["nl", "en-GB", "de"]),
        ("da, en-gb;q=0.8, en;q=0.7", ["da", "en-GB", "en"]),
        # Equal weights keep header order.
        ("it;q=0.5, es;q=0.5, pt;q=0.5", ["it", "es", "pt"]),
        # q=0 means "not acceptable".
        ("fr, de;q=0, nl;q=0.000", ["fr"]),
        ("en;q=1, fr;q=1.000, nl;q=0.001", ["en", "fr", "nl"]),
        # Whitespace and parameter case are tolerated.
        ("  ja ;  Q=0.4 ,ko", ["ko", "ja"]),
        # Repeats (after case normalization) keep their best position.
        ("en-us, EN-US;q=0.1, fr", ["en-US", "fr"]),
        # Three-letter ISO 639-2 codes become their two-letter BCP-47 form.
        ("ger, fre;q=0.5", ["de", "fr"]),
    ],
)
def test_parse_accept_language(header: str | None, expected: list[str]) -> None:
    assert parse_accept_language(header) == expected


@pytest.mark.parametrize(
    "header",
    [
        "*",
        "en_US",
        "fr;q=2",
        "fr;q=1.5",
        "fr;q=0.1234",
        "fr;q=-1",
        "fr;q=",
        "fr;q=abc",
        ";q=0.5",
        ",,,",
        "english please",
    ],
)
def test_malformed_entries_are_dropped(header: str) -> None:
    assert parse_accept_language(header) == []
    assert parse_accept_language(f"{header}, nl;q=0.5") == ["nl"]


USER: Final = CurrentUser(
    id=UUID(int=1),
    display_name="Ada",
    kind=UserKind.HUMAN,
    roles=frozenset(),
    permissions=frozenset(),
    via="session",
)


async def ask(
    header: str | None = None,
    locale: str | None = None,
    *,
    user: CurrentUser | None = None,
    label_language: str = "en",
) -> tuple[list[str], list[str]]:
    """What a route without and one with the ``locale`` parameter get for a request."""
    app = FastAPI()

    @app.get("/plain")
    async def plain(chain: Annotated[list[str], Depends(locale_chain)]) -> list[str]:
        return chain

    @app.get("/parameter")
    async def parameter(
        chain: Annotated[list[str], Depends(locale_chain_or_parameter)],
    ) -> list[str]:
        return chain

    app.dependency_overrides[optional_user] = lambda: user
    app.dependency_overrides[get_app_settings] = lambda: Settings(label_language=label_language)
    headers = {} if header is None else {"Accept-Language": header}
    params = {} if locale is None else {"locale": locale}
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://api.test") as client:
        answers = [
            (await client.get(path, headers=headers, params=params)).json()
            for path in ("/plain", "/parameter")
        ]
    return answers[0], answers[1]


@pytest.fixture
def stored(monkeypatch: pytest.MonkeyPatch) -> None:
    """``USER`` has stored German, then English."""
    monkeypatch.setattr(deps, "stored_languages", lambda user: ("de", "en") if user else ())


STORED = ["de", "en", "und"]


@pytest.mark.parametrize(
    ("header", "expected"),
    [
        ("fr-CA, fr;q=0.9", ["fr-CA", "fr", "und", "en"]),
        ("en-US", ["en-US", "en", "und"]),
        ("nl, en;q=0.5", ["nl", "und", "en"]),
        ("en, fr;q=0.5", ["en", "fr", "und"]),
        ("en;q=0.5, fr", ["fr", "und", "en"]),
    ],
)
async def test_the_header(header: str, expected: list[str]) -> None:
    assert await ask(header) == (expected, expected)
    assert await ask(header, user=USER) == (expected, expected)  # nothing stored


@pytest.mark.parametrize("header", [None, "", "*", "de;q=0", "und"])
async def test_without_a_language_it_is_the_label_language(header: str | None) -> None:
    assert (await ask(header, label_language="nl"))[0] == ["nl", "und", "en"]
    assert (await ask(header))[0] == ["en", "und"]


@pytest.mark.usefixtures("stored")
async def test_precedence() -> None:
    """Contract 1.19c §7.4: the parameter, the stored list, the header, the label language; each
    with the others there."""
    plain, parameter = await ask("fr", "ja", user=USER, label_language="nl")
    assert plain == STORED  # a route without the parameter does not read it
    assert parameter == ["ja", "und", "en"]
    assert await ask("fr", user=USER, label_language="nl") == (STORED, STORED)
    assert (await ask("fr", label_language="nl"))[0] == ["fr", "und", "en"]
    assert (await ask(label_language="nl"))[0] == ["nl", "und", "en"]


@pytest.mark.usefixtures("stored")
@pytest.mark.parametrize("locale", ["", "not a tag!", "und"])
async def test_an_unusable_parameter_counts_as_absent(locale: str) -> None:
    assert (await ask("fr", locale, user=USER))[1] == STORED
    assert (await ask("fr", locale))[1] == ["fr", "und", "en"]


def test_nobody_has_a_stored_list_yet() -> None:
    """Until migration 0022 (contract 1.19c §9, PR 5), which replaces this test."""
    assert deps.stored_languages(USER) == deps.stored_languages(None) == ()
