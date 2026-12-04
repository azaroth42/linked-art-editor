"""GeoNames places as Linked Art, with names by BCP 47 language (Phase 2 Step 2.14).

Inputs, from ``https://download.geonames.org/export/dump/`` (tab-separated, UTF-8, plain or
``.zip``):

- ``allCountries.txt``, or one country's ``<CC>.txt`` (same columns): one place per line
  (``ALL_COUNTRIES_COLUMNS``);
- ``alternateNamesV2.txt``, or ``alternatenames/<CC>.txt``: ``alternateNameId, geonameid,
  isolanguage, alternate name, isPreferredName, isShortName, isColloquial, isHistoric, from,
  to``. LUX's loader reads only ``allCountries``, whose ``alternatenames`` column has no
  languages; the names here come from this file instead, with their language;
- optionally ``hierarchy.txt`` (``parent, child, type``) for ``part_of``.

Each place becomes (``place_record``)::

    {"id": "https://sws.geonames.org/<id>", "type": "Place", "_label": <name>,
     "identified_by": [<the main name, Primary Name, no language>,
                       <each alternate name with its language; preferred ones Primary Name>],
     "defined_by": "POINT(<longitude> <latitude>)",
     "part_of": [{"id": <parent>, "type": "Place"}],
     "equivalent": [{"id": "http://www.wikidata.org/entity/Q…", "type": "Place"}]}

An alternate name's ``isolanguage`` becomes a BCP 47 tag (``lae.labels.langtags.normalize_tag``,
so ``eng`` is ``en``) on a Language reference (the AAT language when the table has it, else
``http://vocab.getty.edu/language/<tag>``, as Getty's own records cite languages) with the tag as
its ``notation``. GeoNames' pseudo-languages are not names: ``link`` (a Wikipedia URL),
``post`` (postal code), ``iata``, ``icao``, ``faac``, ``tcid``, ``unlc``, ``abbr`` are skipped,
``wkdt`` becomes the Wikidata ``equivalent``, and anything else that is no well-formed tag (e.g.
``fr_1793``) is kept as a name without a language. Colloquial and historic names are skipped.
Without an alternate names file, the ``alternatenames`` column gives names without a language,
as in LUX. The URI form ``https://sws.geonames.org/<id>`` is LUX's GeoNames namespace.

The alternate names are held in memory for the places being converted only: a country file is a
few megabytes; ``allCountries`` needs several gigabytes (``docs/questions.md``, "Step 2.14").
"""

from __future__ import annotations

import io
import json
import zipfile
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import IO, Any, Final

from lae.labels.langtags import AAT_LANGUAGE_TAGS, normalize_tag

NAMESPACE: Final = "https://sws.geonames.org/"
WIKIDATA: Final = "http://www.wikidata.org/entity/"
AAT: Final = "http://vocab.getty.edu/aat/"
PRIMARY_NAME: Final = {"id": f"{AAT}300404670", "type": "Type", "_label": "Primary Name"}
GETTY_LANGUAGE: Final = "http://vocab.getty.edu/language/"
CONTEXT: Final = "https://linked.art/ns/v1/linked-art.json"
NOT_NAMES: Final = frozenset({"link", "post", "iata", "icao", "faac", "tcid", "unlc", "abbr"})
WIKIDATA_CODE: Final = "wkdt"

ALL_COUNTRIES_COLUMNS: Final = (
    "geonameid",
    "name",
    "asciiname",
    "alternatenames",
    "latitude",
    "longitude",
    "feature_class",
    "feature_code",
    "country_code",
    "cc2",
    "admin1",
    "admin2",
    "admin3",
    "admin4",
    "population",
    "elevation",
    "dem",
    "timezone",
    "modified",
)

_TAG_TO_AAT: Final = {tag: AAT + number for number, tag in sorted(AAT_LANGUAGE_TAGS.items())}


@contextmanager
def open_text(path: Path) -> Iterator[IO[str]]:
    """The text of a GeoNames file: ``<name>.txt``, or the like-named member of ``<name>.zip``."""
    if path.suffix.lower() != ".zip":
        with path.open("r", encoding="utf-8") as handle:
            yield handle
        return
    with zipfile.ZipFile(path) as archive:
        names = archive.namelist()
        wanted = path.stem + ".txt"
        member = wanted if wanted in names else (names[0] if len(names) == 1 else None)
        if member is None:
            raise ValueError(f"{path} has no {wanted}")
        with archive.open(member) as raw:
            yield io.TextIOWrapper(raw, encoding="utf-8")


def read_places(path: Path) -> Iterator[dict[str, str]]:
    """The rows of an ``allCountries``-format file, as dicts of ``ALL_COUNTRIES_COLUMNS``."""
    with open_text(path) as handle:
        for line in handle:
            if not line.strip() or line.startswith("#"):
                continue
            cells = line.rstrip("\n").split("\t")
            if len(cells) < len(ALL_COUNTRIES_COLUMNS):
                continue
            yield dict(zip(ALL_COUNTRIES_COLUMNS, cells, strict=False))


def read_alternate_names(path: Path, wanted: set[str]) -> dict[str, list[tuple[str, str, bool]]]:
    """``geonameid → [(isolanguage, name, preferred)]`` for the ids in ``wanted``.

    Colloquial and historic names are left out.
    """
    found: dict[str, list[tuple[str, str, bool]]] = {}
    with open_text(path) as handle:
        for line in handle:
            cells = line.rstrip("\n").split("\t")
            if len(cells) < 4 or cells[1] not in wanted:
                continue
            colloquial = len(cells) > 6 and cells[6] == "1"
            historic = len(cells) > 7 and cells[7] == "1"
            if colloquial or historic or not cells[3].strip():
                continue
            preferred = len(cells) > 4 and cells[4] == "1"
            found.setdefault(cells[1], []).append((cells[2].strip(), cells[3].strip(), preferred))
    return found


def read_hierarchy(path: Path, wanted: set[str]) -> dict[str, str]:
    """``child geonameid → parent geonameid`` for the children in ``wanted`` (first parent)."""
    parents: dict[str, str] = {}
    with open_text(path) as handle:
        for line in handle:
            cells = line.rstrip("\n").split("\t")
            if len(cells) >= 2 and cells[1] in wanted and cells[1] not in parents:
                parents[cells[1]] = cells[0]
    return parents


def language_ref(tag: str) -> dict[str, Any]:
    """A Language reference for a BCP 47 tag, with the tag as its ``notation``."""
    uri = _TAG_TO_AAT.get(tag) or GETTY_LANGUAGE + tag
    return {"id": uri, "type": "Language", "_label": tag, "notation": tag}


def place_record(
    place: dict[str, str],
    alternates: Iterable[tuple[str, str, bool]] | None,
    parent: str | None,
) -> dict[str, Any]:
    """One GeoNames place as a Linked Art ``Place`` (module docstring)."""
    geonameid = place["geonameid"]
    name = place["name"].strip() or place["asciiname"].strip()
    names: list[dict[str, Any]] = [
        {"type": "Name", "content": name, "classified_as": [dict(PRIMARY_NAME)]}
    ]
    seen: set[tuple[str | None, str]] = {(None, name)}
    equivalent: list[dict[str, Any]] = []
    if alternates is None:
        alternates = [("", alt.strip(), False) for alt in place["alternatenames"].split(",")]
    for code, content, preferred in alternates:
        if not content:
            continue
        if code == WIKIDATA_CODE:
            if content.startswith("Q") and content[1:].isdigit():
                equivalent.append({"id": WIKIDATA + content, "type": "Place"})
            continue
        if code in NOT_NAMES:
            continue
        tag = normalize_tag(code) if code else None
        if (tag, content) in seen:
            continue
        seen.add((tag, content))
        entry: dict[str, Any] = {"type": "Name", "content": content}
        if tag is not None:
            entry["language"] = [language_ref(tag)]
        if preferred:
            entry["classified_as"] = [dict(PRIMARY_NAME)]
        names.append(entry)
    record: dict[str, Any] = {
        "@context": CONTEXT,
        "id": NAMESPACE + geonameid,
        "type": "Place",
        "_label": name,
        "identified_by": names,
    }
    try:
        latitude, longitude = float(place["latitude"]), float(place["longitude"])
    except ValueError:
        pass
    else:
        record["defined_by"] = f"POINT({longitude} {latitude})"
    if parent:
        record["part_of"] = [{"id": NAMESPACE + parent, "type": "Place"}]
    if equivalent:
        record["equivalent"] = equivalent
    return record


def export_jsonl(
    places_path: Path,
    out: Path,
    *,
    alternate_names: Path | None = None,
    hierarchy: Path | None = None,
    limit: int | None = None,
) -> dict[str, Any]:
    """Convert the places of ``places_path`` to Linked Art JSONL at ``out``; return counts."""
    places = list(read_places(places_path))
    if limit is not None:
        places = places[:limit]
    wanted = {place["geonameid"] for place in places}
    names = read_alternate_names(alternate_names, wanted) if alternate_names else None
    parents = read_hierarchy(hierarchy, wanted) if hierarchy else {}
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", encoding="utf-8") as handle:
        for place in places:
            alternates = names.get(place["geonameid"], []) if names is not None else None
            record = place_record(place, alternates, parents.get(place["geonameid"]))
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
    return {
        "source": str(places_path),
        "alternate_names": str(alternate_names) if alternate_names else None,
        "hierarchy": str(hierarchy) if hierarchy else None,
        "out": str(out),
        "written": len(places),
        "with_alternate_names": sum(1 for gid in wanted if names and gid in names),
        "with_parent": len(parents),
    }
