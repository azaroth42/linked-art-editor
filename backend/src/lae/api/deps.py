"""FastAPI dependencies shared by the API routers: the languages of a request.

``locale_chain`` is the order the texts of an answer are chosen in (contract 1.19c §2.1; the order
itself is ``lae.labels.order``), as language ranges for ``lae.labels.transclude``. The languages
asked for are, the first there is of:

1. the ``locale`` query parameter, on the routes that have one (``locale_chain_or_parameter``);
2. the signed-in user's stored list (``stored_languages``);
3. ``Accept-Language``;
4. nothing: the installation's label language.

A public document at ``/id/{uuid}`` does not depend on who asks for it, except its HTML page
(``public_chain``). No other code builds such a list (``tests/labels/test_order.py``).
"""

from __future__ import annotations

import re
from typing import Annotated, Final

from fastapi import Depends, Query, Request

from lae.app import get_app_settings
from lae.auth import CurrentUser, optional_user
from lae.labels.langtags import normalize_tag
from lae.labels.order import Asked, asked_for, language_order
from lae.settings import Settings

_QVALUE_RE: Final = re.compile(r"0(?:\.[0-9]{0,3})?|1(?:\.0{0,3})?")
"""RFC 9110 §12.4.2 ``qvalue``."""


def _quality(parameters: list[str]) -> float | None:
    """Return the ``q`` weight among an entry's parameters (1 if absent); ``None`` if malformed."""
    for parameter in parameters:
        name, _, value = parameter.partition("=")
        if name.strip().lower() == "q":
            value = value.strip()
            return float(value) if _QVALUE_RE.fullmatch(value) else None
    return 1.0


def parse_accept_language(header: str | None) -> list[str]:
    """Return the language ranges of an ``Accept-Language`` value, best first, without repeats.

    Entries are ordered by quality, ties in header order. Entries with ``q=0`` (not acceptable),
    the ``*`` wildcard (``default_label`` already covers "any language"), and malformed entries
    are dropped; ranges are put in canonical case (``en-us`` → ``en-US``).
    """
    if not header:
        return []
    weighted: list[tuple[float, int, str]] = []
    for position, entry in enumerate(header.split(",")):
        language_range, *parameters = entry.split(";")
        quality = _quality(parameters)
        tag = normalize_tag(language_range)
        if quality is None or quality <= 0 or tag is None:
            continue
        weighted.append((-quality, position, tag))
    chain: list[str] = []
    for _, _, tag in sorted(weighted):
        if tag not in chain:
            chain.append(tag)
    return chain


def stored_languages(user: CurrentUser | None) -> tuple[str, ...]:
    """The languages ``user`` has stored, best first; none for an anonymous caller.

    **PR 5 of contract 1.19c fills this in**: it returns ``user.languages`` once migration 0022 and
    ``CurrentUser.languages`` exist. Until then nobody has a stored list.
    """
    return ()


def asked_languages(locale: str | None, user: CurrentUser | None, header: str | None) -> Asked:
    """The languages asked for: ``locale``, else the stored list of ``user``, else ``header``
    (``Accept-Language``). One without a usable tag counts as absent."""
    for tags in ((locale,) if locale else (), stored_languages(user)):
        asked = asked_for(tags, chosen=True)
        if asked.ranges:
            return asked
    return asked_for(parse_accept_language(header), chosen=False)


def public_chain(request: Request, user: CurrentUser | None, settings: Settings) -> list[str]:
    """``locale_chain`` of a public document, for a ``user`` the caller has looked up (``None`` for
    a representation that is the same for everybody)."""
    asked = asked_languages(None, user, request.headers.get("accept-language"))
    return language_order(asked, settings.label_language)


def locale_chain(
    request: Request,
    user: Annotated[CurrentUser | None, Depends(optional_user)],
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> list[str]:
    """FastAPI dependency: the order of languages for this caller, as language ranges."""
    return public_chain(request, user, settings)


def locale_chain_or_parameter(
    request: Request,
    user: Annotated[CurrentUser | None, Depends(optional_user)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    locale: Annotated[
        str | None,
        Query(description="BCP 47 tag asked for instead of the caller's own languages."),
    ] = None,
) -> list[str]:
    """``locale_chain`` for a route with a ``locale`` parameter; a malformed one is ignored."""
    asked = asked_languages(locale, user, request.headers.get("accept-language"))
    return language_order(asked, settings.label_language)
