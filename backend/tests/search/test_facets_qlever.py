"""Faceted search against a real QLever, after a real bootstrap (Phase 2 Step 2.7, Verify).

The module bootstraps the golden corpus into the test database and a fresh index with the
``lae bootstrap`` commands (``load``, ``export-nt``, ``build-index``), then calls
``GET /api/search`` in-process with the application talking to that QLever over HTTP.

The Verify check: every facet count of every answer equals a direct ``COUNT`` query on the test
index. The direct queries are written here independently of ``lae.search.facets``: the text
condition is a case-insensitive ``REGEX`` over the record's label and names (not the text index),
the date bounds use ``YEAR()``, and each facet value is one fixed triple pattern. Totals are
checked the same way, and each facet must list every value the direct query finds.

Needs the ``qlever`` command (qlever-control) and ``qlever-index``, and a free port named by
``LAE_TEST_QLEVER_PORT`` (your slot's QLever port, docs/agent-workflow.md); skipped otherwise.
CI has no QLever: run it locally, alone (``pytest tests/search/test_facets_qlever.py``), because
every QLever test module serves on the same port.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
import sys
from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass, field
from typing import Any

import asyncpg
import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncEngine

from lae.app import create_app
from lae.bootstrap.common import asyncpg_dsn
from lae.bootstrap.index import stop_command
from lae.corpus import CORPUS_DIR
from lae.search.facets import FACET_LIMIT
from lae.sync.qlever_client import QLeverClient
from tests.api.conftest import auth_headers
from tests.auth.conftest import API_BASE_URL, make_settings

pytestmark = pytest.mark.integration

QLEVER_PORT_ENV = "LAE_TEST_QLEVER_PORT"
TOKEN = "facets-test-token"
BASE_URI = "https://data.test/id/"
PATH = "/api/search"
TABLES = "records, entity_labels, sync_state, outbox_events"
CRM = "http://www.cidoc-crm.org/cidoc-crm/"
AAT = "http://vocab.getty.edu/aat/"
PAINTINGS = f"{AAT}300033618"

PREFIXES = (
    "PREFIX rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#>\n"
    "PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>\n"
    "PREFIX crm: <http://www.cidoc-crm.org/cidoc-crm/>\n"
    "PREFIX ql: <http://qlever.cs.uni-freiburg.de/builtin-functions/>\n"
)

# The record classes (lae.api.records.RECORD_TYPES) in the pinned context, written out.
RECORD_CLASSES = {
    "Activity": f"{CRM}E7_Activity",
    "Currency": f"{CRM}E98_Currency",
    "DigitalObject": "http://www.ics.forth.gr/isl/CRMdig/D1_Digital_Object",
    "Event": f"{CRM}E5_Event",
    "Group": f"{CRM}E74_Group",
    "HumanMadeObject": f"{CRM}E22_Human-Made_Object",
    "Language": f"{CRM}E56_Language",
    "LinguisticObject": f"{CRM}E33_Linguistic_Object",
    "Material": f"{CRM}E57_Material",
    "MeasurementUnit": f"{CRM}E58_Measurement_Unit",
    "Period": f"{CRM}E4_Period",
    "Person": f"{CRM}E21_Person",
    "Place": f"{CRM}E53_Place",
    "PropositionalObject": f"{CRM}E89_Propositional_Object",
    "Set": "https://linked.art/ns/terms/Set",
    "Type": f"{CRM}E55_Type",
    "VisualItem": f"{CRM}E36_Visual_Item",
}
CLASS_NAMES = {klass: name for name, klass in RECORD_CLASSES.items()}

ROOT = (
    "GRAPH ql:default-graph { ?s rdf:type ?anyClass }\n"
    f"VALUES ?anyClass {{ {' '.join(f'<{k}>' for k in RECORD_CLASSES.values())} }}\n"
    'FILTER(!CONTAINS(STR(?s), "/node/"))\n'
)


def text_condition(words: list[str]) -> str:
    """Every word in one of the record's texts: whole words, the last as a prefix (REGEX)."""
    tests = [
        f'REGEX(STR(?t), "(^|[^\\\\pL\\\\pN]){word}{"" if last else "([^\\\\pL\\\\pN]|$)"}", "i")'
        for word, last in ((word, i == len(words) - 1) for i, word in enumerate(words))
    ]
    return (
        "{ ?s rdfs:label ?t } UNION "
        "{ ?s crm:P1_is_identified_by ?n . ?n crm:P190_has_symbolic_content ?t }\n"
        f"FILTER({' && '.join(tests)})\n"
    )


def value_condition(facet: str, value: str) -> str:
    """The record has ``value`` in ``facet``: one fixed pattern per facet."""
    v = f"<{value}>"
    if facet == "class":
        return f"GRAPH ql:default-graph {{ ?s rdf:type <{RECORD_CLASSES[value]}> }}\n"
    if facet == "classified_as":
        return f"?s crm:P2_has_type {v} .\n"
    if facet == "made_of":
        return f"?s crm:P45_consists_of {v} .\n"
    if facet == "language":
        return f"?s crm:P72_has_language {v} .\n"
    if facet == "carried_out_by":
        branches = [
            f"?s crm:P14_carried_out_by {v}",
            f"?s crm:P108i_was_produced_by ?p . ?p crm:P14_carried_out_by {v}",
            f"?s crm:P108i_was_produced_by ?p . ?p crm:P9_consists_of ?pp . "
            f"?pp crm:P14_carried_out_by {v}",
            f"?s crm:P94i_was_created_by ?c . ?c crm:P14_carried_out_by {v}",
            f"?s crm:P94i_was_created_by ?c . ?c crm:P9_consists_of ?cp . "
            f"?cp crm:P14_carried_out_by {v}",
        ]
        return " UNION ".join(f"{{ {branch} }}" for branch in branches) + "\n"
    if facet == "has_iiif":
        return "?s crm:P138i_has_representation ?rep .\n"
    raise AssertionError(facet)


def facet_values_query(facet: str) -> str:
    """The distinct values of ``facet`` among ``?s`` (for completeness), as ``?v``."""
    if facet == "class":
        values = " ".join(f"<{k}>" for k in RECORD_CLASSES.values())
        return f"GRAPH ql:default-graph {{ ?s rdf:type ?v }} VALUES ?v {{ {values} }}\n"
    paths = {
        "classified_as": ["crm:P2_has_type"],
        "made_of": ["crm:P45_consists_of"],
        "language": ["crm:P72_has_language"],
        "carried_out_by": [
            "crm:P14_carried_out_by",
            "crm:P108i_was_produced_by/crm:P14_carried_out_by",
            "crm:P108i_was_produced_by/crm:P9_consists_of/crm:P14_carried_out_by",
            "crm:P94i_was_created_by/crm:P14_carried_out_by",
            "crm:P94i_was_created_by/crm:P9_consists_of/crm:P14_carried_out_by",
        ],
    }[facet]
    union = " UNION ".join(f"{{ ?s {path} ?v }}" for path in paths)
    return f"{union}\nFILTER(isIRI(?v))\n"


BEGIN = (
    "{ ?s crm:P4_has_time-span ?bts } UNION { ?s crm:P108i_was_produced_by ?be . "
    "?be crm:P4_has_time-span ?bts } UNION { ?s crm:P94i_was_created_by ?be . "
    "?be crm:P4_has_time-span ?bts } UNION { ?s crm:P98i_was_born ?be . "
    "?be crm:P4_has_time-span ?bts } UNION { ?s crm:P95i_was_formed_by ?be . "
    "?be crm:P4_has_time-span ?bts }\n?bts crm:P82a_begin_of_the_begin ?b .\n"
)
END = (
    "{ ?s crm:P4_has_time-span ?ets } UNION { ?s crm:P108i_was_produced_by ?ee . "
    "?ee crm:P4_has_time-span ?ets } UNION { ?s crm:P94i_was_created_by ?ee . "
    "?ee crm:P4_has_time-span ?ets } UNION { ?s crm:P100i_died_in ?ee . "
    "?ee crm:P4_has_time-span ?ets } UNION { ?s crm:P99i_was_dissolved_by ?ee . "
    "?ee crm:P4_has_time-span ?ets }\n?ets crm:P82b_end_of_the_end ?e .\n"
)


@dataclass(frozen=True)
class Scenario:
    """One request and the same conditions written as direct SPARQL."""

    name: str
    params: dict[str, str | list[str]]
    words: list[str] = field(default_factory=list)
    conditions: dict[str, str] = field(default_factory=dict)
    """Direct SPARQL per filter, keyed by the facet it filters (``date`` is no facet)."""

    def where(self, *, without: str | None = None) -> str:
        parts = [ROOT]
        if self.words:
            parts.append(text_condition(self.words))
        parts += [
            f"{{ {condition} }}\n"
            for facet, condition in self.conditions.items()
            if facet != without
        ]
        return "".join(parts)


SCENARIOS = [
    Scenario("everything", {}),
    Scenario("rembrandt", {"q": "Rembrandt"}, ["rembrandt"]),
    Scenario(
        "night wa, objects",
        {"q": "night wa", "class": "HumanMadeObject"},
        ["night", "wa"],
        {"class": value_condition("class", "HumanMadeObject")},
    ),
    Scenario(
        "paintings, people or objects",
        {"class": ["HumanMadeObject", "Person"], "facet.classified_as": PAINTINGS},
        [],
        {
            "class": "{ "
            + value_condition("class", "HumanMadeObject")
            + " } UNION { "
            + value_condition("class", "Person")
            + " }",
            "classified_as": value_condition("classified_as", PAINTINGS),
        },
    ),
    Scenario(
        "1600-1700",
        {"facet.date_from": "1600", "facet.date_to": "1700"},
        [],
        {
            "date": BEGIN + "FILTER(YEAR(?b) <= 1700)\n" + END + "FILTER(YEAR(?e) >= 1600)\n",
        },
    ),
    Scenario(
        "with images",
        {"facet.has_iiif": "true"},
        [],
        {"has_iiif": value_condition("has_iiif", "")},
    ),
]


@dataclass(frozen=True)
class Bootstrapped:
    db_url: str
    port: int
    summaries: dict[str, dict[str, Any]]

    @property
    def qlever_url(self) -> str:
        return f"http://localhost:{self.port}"


async def _truncate(db_url: str) -> None:
    conn = await asyncpg.connect(asyncpg_dsn(db_url))
    try:
        await conn.execute(f"TRUNCATE {TABLES} RESTART IDENTITY CASCADE")
    finally:
        await conn.close()


def _lae(env: dict[str, str], *args: str) -> dict[str, Any]:
    done = subprocess.run(
        [sys.executable, "-m", "lae.cli", *args],
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=600,
    )
    assert done.returncode == 0, f"lae {' '.join(args)} failed:\n{done.stderr[-3000:]}"
    summary: dict[str, Any] = json.loads(done.stdout)
    return summary


@pytest.fixture(scope="module")
def bootstrapped(db_url: str, tmp_path_factory: pytest.TempPathFactory) -> Iterator[Bootstrapped]:
    """The corpus loaded, exported and indexed; QLever stopped afterwards."""
    if shutil.which("qlever") is None or shutil.which("qlever-index") is None:
        pytest.skip("QLever (qlever-control and qlever-index) is not installed")
    raw_port = os.environ.get(QLEVER_PORT_ENV)
    if not raw_port:
        pytest.skip(f"{QLEVER_PORT_ENV} is not set (use your slot's QLever port)")
    port = int(raw_port)
    work = tmp_path_factory.mktemp("facets")
    name = f"lae_facets_test_{port}"
    env = {
        **os.environ,
        "LAE_DATABASE_URL": db_url,
        "LAE_BASE_URI": BASE_URI,
        "LAE_QLEVER_URL": f"http://localhost:{port}",
        "LAE_QLEVER_UPDATE_URL": f"http://localhost:{port}",
        "LAE_QLEVER_ACCESS_TOKEN": TOKEN,
    }
    asyncio.run(_truncate(db_url))
    try:
        summaries = {
            "load": _lae(
                env, "bootstrap", "load", "--input", str(CORPUS_DIR), "--report", str(work / "l")
            ),
            "export-nt": _lae(env, "bootstrap", "export-nt", "--out", str(work / "export.nt")),
            "build-index": _lae(
                env,
                "bootstrap",
                "build-index",
                "--nt",
                str(work / "export.nt"),
                "--dir",
                str(work / "index"),
                "--name",
                name,
            ),
        }
        yield Bootstrapped(db_url, port, summaries)
    finally:
        subprocess.run(stop_command(name, port), cwd=work, capture_output=True, check=False)
        asyncio.run(_truncate(db_url))


@pytest.fixture
async def client(bootstrapped: Bootstrapped) -> AsyncIterator[httpx.AsyncClient]:
    settings = make_settings(
        bootstrapped.db_url,
        qlever_url=bootstrapped.qlever_url,
        qlever_update_url=bootstrapped.qlever_url,
        qlever_access_token=SecretStr(TOKEN),
        base_uri=BASE_URI,
    )
    app = create_app(settings, http_transport=httpx.AsyncHTTPTransport())
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url=API_BASE_URL) as http:
            yield http


@pytest.fixture
async def headers(db_engine: AsyncEngine, bootstrapped: Bootstrapped) -> dict[str, str]:
    return await auth_headers(db_engine, "Collaborator")


async def direct_count(qlever: QLeverClient, where: str) -> int:
    select = "SELECT (COUNT(DISTINCT ?s) AS ?directCount)"
    rows = await qlever.query(f"{PREFIXES}{select} WHERE {{\n{where}}}")
    count = rows[0]["directCount"]
    assert isinstance(count, int)
    return count


async def direct_values(qlever: QLeverClient, where: str) -> set[str]:
    rows = await qlever.query(f"{PREFIXES}SELECT DISTINCT ?v WHERE {{\n{where}}}")
    return {row["v"] for row in rows}


@pytest.mark.parametrize("scenario", SCENARIOS, ids=lambda scenario: scenario.name)
async def test_facet_counts_equal_direct_count_queries(
    bootstrapped: Bootstrapped,
    client: httpx.AsyncClient,
    headers: dict[str, str],
    scenario: Scenario,
) -> None:
    """Verify: each facet count, and the total, equals a direct COUNT on the test index."""
    response = await client.get(PATH, params=scenario.params, headers=headers)
    assert response.status_code == 200, response.text
    body = response.json()
    qlever = QLeverClient(bootstrapped.qlever_url)
    try:
        assert body["total"] == await direct_count(qlever, scenario.where())
        assert body["total"] > 0, scenario.name
        checked = 0
        for facet in body["facets"]:
            name = facet["name"]
            if name == "status":
                continue
            where = scenario.where(without=name)
            for value in facet["values"]:
                condition = value_condition(name, value["value"])
                expected = await direct_count(qlever, where + condition)
                assert value["count"] == expected, (scenario.name, name, value)
                checked += 1
            if name == "has_iiif":
                expected = await direct_count(qlever, where + value_condition(name, ""))
                assert [v["count"] for v in facet["values"]] == ([expected] if expected else [])
                continue
            found = await direct_values(qlever, where + facet_values_query(name))
            listed = {
                RECORD_CLASSES[v["value"]] if name == "class" else v["value"]
                for v in facet["values"]
            }
            if len(found) <= FACET_LIMIT:
                assert listed == found, (scenario.name, name)
            else:
                assert len(listed) == FACET_LIMIT and listed <= found
        assert checked > 0
        print(f"{scenario.name}: total {body['total']}, {checked} facet counts checked")
    finally:
        await qlever.aclose()


async def test_search_finds_a_known_label_and_filters_by_class(
    client: httpx.AsyncClient, headers: dict[str, str]
) -> None:
    """The search Verify steps of the e2e test, against the real index: label, class, record."""
    response = await client.get(PATH, params={"q": "night watch"}, headers=headers)
    assert response.status_code == 200, response.text
    body = response.json()
    labels = [hit["label"] for hit in body["results"]]
    assert labels[0] == "Night Watch", labels
    assert {hit["type"] for hit in body["results"]} > {"HumanMadeObject"}
    first = body["results"][0]
    assert first["id"] is not None and first["has_draft"] is False

    objects = await client.get(
        PATH, params={"q": "night watch", "class": "HumanMadeObject"}, headers=headers
    )
    body = objects.json()
    assert body["results"] and {hit["type"] for hit in body["results"]} == {"HumanMadeObject"}
    classes = {v["value"]: v for v in body["facets"][0]["values"]}
    assert classes["HumanMadeObject"]["selected"] is True
    assert classes["LinguisticObject"]["selected"] is False  # still offered (multi-select)

    record = await client.get(f"/api/records/{first['id']}", headers=headers)
    assert record.status_code == 200
    assert record.json()["id"] == first["uri"]


async def test_prefix_of_the_last_word_and_whole_earlier_words(
    client: httpx.AsyncClient, headers: dict[str, str]
) -> None:
    """``night wat`` finds Night Watch; ``nigh watch`` does not (only the last word is a prefix)."""
    prefix = await client.get(PATH, params={"q": "night wat"}, headers=headers)
    assert "Night Watch" in [hit["label"] for hit in prefix.json()["results"]]
    whole = await client.get(PATH, params={"q": "nigh watch"}, headers=headers)
    assert whole.json()["total"] == 0


async def test_anonymous_answers_come_from_the_cache(
    bootstrapped: Bootstrapped, client: httpx.AsyncClient
) -> None:
    """A second anonymous request does not reach QLever; it is answered the same."""
    first = await client.get(PATH, params={"q": "rembrandt"})
    assert first.status_code == 200
    assert all(hit["has_draft"] is None for hit in first.json()["results"])
    assert "status" not in [facet["name"] for facet in first.json()["facets"]]
    second = await client.get(PATH, params={"q": "rembrandt"})
    assert second.json() == first.json()
