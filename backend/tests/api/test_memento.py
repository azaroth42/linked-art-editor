"""Memento (RFC 7089) on ``/id/{uuid}`` and ``/id/{uuid}/timemap`` (Phase 2 Step 2.16).

The guide's **Verify** is ``test_a_datetime_between_two_revisions_gets_the_earlier_one``.
``lae.api.versions`` resolves ``?version=N`` and ``Accept-Datetime`` alike; the Step 1.6 tests in
``test_public.py`` cover ``?version=N`` itself.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncEngine
from uuid_utils.compat import uuid7

from lae.api.public import TIMEGATE_VARY, VARY
from lae.api.versions import http_date, parse_accept_datetime
from lae.db.models import RecordStatus
from tests.api.conftest import (
    BASE_URI,
    a_while_ago,
    id_of,
    insert_record,
    insert_revision,
    new_uri,
    titled_record,
)
from tests.api.test_public import LOCAL_NODE_IRI, path_of
from tests.auth.conftest import Served

JSONLD = {"Accept": "application/ld+json"}
T1 = a_while_ago()
T2 = T1 + timedelta(days=1)
T3 = T1 + timedelta(days=2)
NAMES = {1: "First state", 2: "Second state", 3: "Third state"}


async def three_versions(engine: AsyncEngine) -> str:
    """A record at version 3 with a revision row per version, published at T1, T2 and T3."""
    uri = new_uri()
    type_uri = f"https://vocab.test/{uuid7()}"
    data = {n: titled_record(uri, NAMES[n], f"{NAMES[n]} (fr)", type_uri) for n in NAMES}
    await insert_record(engine, data[3], version=3, updated_at=T3)
    for version, when in ((1, T1), (2, T2), (3, T3)):
        await insert_revision(engine, id_of(uri), version, data[version], created_at=when)
    return uri


async def get(served: Served, uri: str, when: str | None = None, **params: Any) -> httpx.Response:
    headers = dict(JSONLD)
    if when is not None:
        headers["Accept-Datetime"] = when
    return await served.client.get(path_of(uri), headers=headers, params=params)


def label_of(response: httpx.Response) -> str:
    assert response.status_code == 200, response.text
    assert not LOCAL_NODE_IRI.search(response.text)
    label: str = response.json()["_label"]
    return label


def links(response: httpx.Response) -> str:
    return response.headers["link"]


def assert_timegate_links(response: httpx.Response, uri: str) -> None:
    assert links(response) == (
        f'<{uri}>; rel="original timegate", '
        f'<{uri}/timemap>; rel="timemap"; type="application/link-format"'
    )


# -- Verify ---------------------------------------------------------------------------------------


async def test_a_datetime_between_two_revisions_gets_the_earlier_one(
    served: Served, db_engine: AsyncEngine
) -> None:
    uri = await three_versions(db_engine)
    response = await get(served, uri, http_date(T1 + timedelta(hours=12)))
    assert label_of(response) == NAMES[1]
    assert response.headers["memento-datetime"] == http_date(T1)
    assert response.headers["content-location"] == f"{uri}?version=1"
    assert response.headers["vary"] == TIMEGATE_VARY
    assert response.headers["last-modified"] == http_date(T1)
    assert_timegate_links(response, uri)


# -- selection ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("when", "version"),
    [
        (T1 - timedelta(days=30), 1),  # before the first Memento: the first (RFC 7089 §4.5.3)
        (T1, 1),
        (T2 - timedelta(seconds=1), 1),
        (T2, 2),
        (T3 - timedelta(seconds=1), 2),
        (T3, 3),
        (T3 + timedelta(days=365), 3),  # after the last: the last
    ],
)
async def test_the_greatest_version_published_at_or_before_the_datetime(
    served: Served, db_engine: AsyncEngine, when: datetime, version: int
) -> None:
    uri = await three_versions(db_engine)
    response = await get(served, uri, http_date(when))
    assert label_of(response) == NAMES[version]
    assert response.headers["content-location"] == f"{uri}?version={version}"
    assert response.headers["memento-datetime"] == http_date({1: T1, 2: T2, 3: T3}[version])


async def test_a_memento_datetime_asked_for_again_gives_the_same_version(
    served: Served, db_engine: AsyncEngine
) -> None:
    """``created_at`` has microseconds, HTTP dates whole seconds: compared at the second."""
    uri = new_uri()
    type_uri = f"https://vocab.test/{uuid7()}"
    first, second = (titled_record(uri, NAMES[n], "fr", type_uri) for n in (1, 2))
    late_in_second = T2 + timedelta(microseconds=900_000)
    await insert_record(db_engine, second, version=2, updated_at=late_in_second)
    await insert_revision(db_engine, id_of(uri), 1, first, created_at=T1)
    await insert_revision(db_engine, id_of(uri), 2, second, created_at=late_in_second)
    current = await get(served, uri, http_date(T3))
    assert current.headers["memento-datetime"] == http_date(T2)
    again = await get(served, uri, current.headers["memento-datetime"])
    assert label_of(again) == NAMES[2]


async def test_a_bulk_loaded_version_without_a_revision_row_is_a_memento(
    served: Served, db_engine: AsyncEngine
) -> None:
    uri = new_uri()
    data = titled_record(uri, "Loaded", "Chargé", f"https://vocab.test/{uuid7()}")
    await insert_record(db_engine, data, version=1, updated_at=T2)
    for when in (T1, T3):
        response = await get(served, uri, http_date(when))
        assert label_of(response) == "Loaded"
        assert response.headers["memento-datetime"] == http_date(T2)
        assert response.headers["content-location"] == f"{uri}?version=1"
    timemap = await served.client.get(path_of(uri) + "/timemap")
    assert f'<{uri}?version=1>; rel="first last memento"; datetime="{http_date(T2)}"' in (
        timemap.text
    )


# -- headers of the three kinds of answer ---------------------------------------------------------


async def test_the_current_version_is_the_original_and_its_own_timegate(
    served: Served, db_engine: AsyncEngine
) -> None:
    uri = await three_versions(db_engine)
    response = await get(served, uri)
    assert label_of(response) == NAMES[3]
    assert response.headers["vary"] == TIMEGATE_VARY
    assert "memento-datetime" not in response.headers
    assert "content-location" not in response.headers
    assert_timegate_links(response, uri)
    head = await served.client.head(
        path_of(uri), headers={**JSONLD, "Accept-Datetime": http_date(T2)}
    )
    assert head.status_code == 200
    assert head.headers["memento-datetime"] == http_date(T2)


async def test_version_n_is_a_memento_that_does_not_vary_on_accept_datetime(
    served: Served, db_engine: AsyncEngine
) -> None:
    uri = await three_versions(db_engine)
    for when in (None, http_date(T3)):  # ?version wins: a URI-M is not a TimeGate
        response = await get(served, uri, when, version=2)
        assert label_of(response) == NAMES[2]
        assert response.headers["memento-datetime"] == http_date(T2)
        assert response.headers["vary"] == VARY
        assert "accept-datetime" not in response.headers["vary"].lower()
        assert "content-location" not in response.headers
        assert_timegate_links(response, uri)
    assert (await get(served, uri, http_date(T3), version=9)).status_code == 404


async def test_turtle_html_and_conditional_requests_follow_the_datetime(
    served: Served, db_engine: AsyncEngine
) -> None:
    uri = await three_versions(db_engine)
    when = {"Accept-Datetime": http_date(T2)}
    turtle = await served.client.get(path_of(uri), headers={**when, "Accept": "text/turtle"})
    assert turtle.status_code == 200 and NAMES[2] in turtle.text and NAMES[3] not in turtle.text
    html = await served.client.get(path_of(uri), headers={**when, "Accept": "text/html"})
    assert html.status_code == 200 and NAMES[2] in html.text
    assert html.headers["memento-datetime"] == http_date(T2)
    first = await get(served, uri, http_date(T2))
    cached = await served.client.get(
        path_of(uri), headers={**JSONLD, **when, "If-None-Match": first.headers["etag"]}
    )
    assert cached.status_code == 304
    assert cached.headers["memento-datetime"] == http_date(T2)
    current = await served.client.get(
        path_of(uri), headers={**JSONLD, "If-None-Match": first.headers["etag"]}
    )
    assert current.status_code == 200  # another version, another tag


# -- malformed and unusual requests ---------------------------------------------------------------


@pytest.mark.parametrize(
    "value",
    [
        "yesterday",
        "2026-01-02T03:04:05Z",
        "Fri, 02 Jan 2026 03:04:05 UTC",
        "Fri, 02 Jan 2026 03:04:05 +0000",
        "Mon, 02 Jan 2026 03:04:05 GMT",  # 2 January 2026 is a Friday
        "Fri, 32 Jan 2026 03:04:05 GMT",
        "fri, 02 jan 2026 03:04:05 GMT",  # RFC 1123 names are case-sensitive here
        "Friday, 02-Jan-26 03:04:05 GMT",  # RFC 850: not allowed by RFC 7089 §2.1.1
        "",
    ],
)
async def test_a_malformed_accept_datetime_is_400(
    served: Served, db_engine: AsyncEngine, value: str
) -> None:
    uri = await three_versions(db_engine)
    response = await get(served, uri, value)
    assert response.status_code == 400
    assert response.json()["code"] == "LAE-REC-011"
    assert response.json()["params"] == {"value": value}


def test_parse_accept_datetime() -> None:
    assert parse_accept_datetime("Fri, 02 Jan 2026 03:04:05 GMT") == T1
    assert parse_accept_datetime(" Thu, 31 May 2007 20:35:00 GMT ") == datetime(
        2007, 5, 31, 20, 35, tzinfo=UTC
    )
    assert http_date(T1) == "Fri, 02 Jan 2026 03:04:05 GMT"
    assert http_date(T1 + timedelta(microseconds=999_999)) == "Fri, 02 Jan 2026 03:04:05 GMT"


async def test_status_is_checked_before_the_datetime(
    served: Served, db_engine: AsyncEngine
) -> None:
    when = {"Accept-Datetime": http_date(T2), **JSONLD}
    deleted = new_uri()
    await insert_record(
        db_engine,
        titled_record(deleted, "Gone", "Parti", "https://vocab.test/x"),
        version=2,
        status=RecordStatus.DELETED,
    )
    target = await three_versions(db_engine)
    merged = new_uri()
    await insert_record(
        db_engine,
        titled_record(merged, "Moved", "Déplacé", "https://vocab.test/x"),
        version=2,
        status=RecordStatus.MERGED,
        merged_into=id_of(target),
    )
    draft = new_uri()
    await insert_record(
        db_engine, titled_record(draft, "Draft", "Brouillon", "https://vocab.test/x"), version=0
    )
    client = served.client
    assert (await client.get(path_of(deleted), headers=when)).status_code == 410
    assert (await client.get(path_of(deleted) + "/timemap")).status_code == 410
    moved = await client.get(path_of(merged), headers=when)
    assert (moved.status_code, moved.headers["location"]) == (301, target)
    moved_map = await client.get(path_of(merged) + "/timemap")
    assert (moved_map.status_code, moved_map.headers["location"]) == (301, f"{target}/timemap")
    assert moved_map.headers["cache-control"] == "no-cache"
    for unseen in (draft, new_uri()):
        assert (await client.get(path_of(unseen), headers=when)).status_code == 404
        assert (await client.get(path_of(unseen) + "/timemap")).status_code == 404
    assert (await client.get("/id/not-a-uuid/timemap")).status_code == 404


# -- TimeMap --------------------------------------------------------------------------------------


async def test_timemap_lists_every_version_in_link_format(
    served: Served, db_engine: AsyncEngine
) -> None:
    uri = await three_versions(db_engine)
    response = await served.client.get(path_of(uri) + "/timemap")
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/link-format"
    assert not LOCAL_NODE_IRI.search(response.text)
    assert response.text == (
        f'<{uri}>; rel="original timegate",\n'
        f'<{uri}/timemap>; rel="self"; type="application/link-format"; '
        f'from="{http_date(T1)}"; until="{http_date(T3)}",\n'
        f'<{uri}?version=1>; rel="first memento"; datetime="{http_date(T1)}",\n'
        f'<{uri}?version=2>; rel="memento"; datetime="{http_date(T2)}",\n'
        f'<{uri}?version=3>; rel="last memento"; datetime="{http_date(T3)}"\n'
    )
    # Every URI-M it lists serves that version, with that Memento-Datetime.
    for target, when in re.findall(
        r'<([^>]+\?version=\d)>; rel="[^"]*"; datetime="([^"]+)"', response.text
    ):
        memento = await served.client.get(target.removeprefix(BASE_URI[:-4]), headers=JSONLD)
        assert memento.status_code == 200
        assert memento.headers["memento-datetime"] == when
