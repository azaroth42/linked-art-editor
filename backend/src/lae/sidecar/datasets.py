"""What a sidecar dataset is: ids, graph IRIs, versions, files on disk, and error codes (ADR-0057).

**Ids.** ``SIDECAR_DATASET_IDS`` (``aat``, ``ulan``, ``tgn``, ``wikidata``, ``geonames``); the
id is also the ``entity_labels.source`` of the dataset's entities.

**Graph.** Each loaded version lives in its own QLever graph, ``urn:graph:sidecar:<id>:<version>``
(``version_graph``). A load builds the new version's graph beside the live one and swaps
``sidecar_datasets.graph_iri`` to it, then drops the old graph. QLever's default graph is the
union of every graph, so every query that does not name a graph sees the live sidecars.

**Version.** 1 to 64 characters, letters, digits, ``.``, ``_``, ``-``, starting with a letter
or digit (``VERSION_PATTERN``): it becomes part of an IRI and of file names.

**Files.** Under ``Settings.sidecar_dir`` (default ``deploy/data/sidecars``, git-ignored), one
directory per dataset id (``dataset_dir``):

- ``raw/``: what a source adapter fetched or read, as it came (``lae.sidecar.sources``);
- ``uploads/``: files sent to ``POST /api/admin/sidecars/{id}/load``;
- ``<version>.nq.gz``: the N-Quads of a loaded version, which ``lae bootstrap export-nt``
  copies into a rebuilt index (``nquads_path``);
- ``<version>.report.jsonl``: the records a load rejected, one JSON line each.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Final

from lae.db.models import SIDECAR_DATASET_IDS
from lae.settings import Settings

SIDECAR_DIR: Final = Path(__file__).resolve().parents[4] / "deploy" / "data" / "sidecars"
"""Default ``Settings.sidecar_dir``: ``deploy/data/sidecars`` in the repository."""

GRAPH_PREFIX: Final = "urn:graph:sidecar:"
VERSION_PATTERN: Final = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")

UNKNOWN_DATASET: Final = "LAE-SIDECAR-001"
"""404: no sidecar dataset has this id; params ``dataset_id``, ``allowed``."""
INVALID_VERSION: Final = "LAE-SIDECAR-002"
"""422: the version is not 1–64 letters, digits, ``.``, ``_`` or ``-``; param ``version``."""
SOURCE_UNREADABLE: Final = "LAE-SIDECAR-003"
"""422: the source file is missing, unreadable, or outside ``sidecar_dir``; param ``path``."""
DATASET_BUSY: Final = "LAE-SIDECAR-004"
"""409: a load or unload of this dataset is running; param ``dataset_id``."""
VERSION_ACTIVE: Final = "LAE-SIDECAR-005"
"""409: this version is already the live one (unload it first, or load a new version)."""
QLEVER_FAILED: Final = "LAE-SIDECAR-006"
"""503: QLever refused or failed a graph update or a query; nothing was swapped."""
NO_RECORDS: Final = "LAE-SIDECAR-007"
"""422: the source file has no record that could be loaded; params ``read``, ``rejected``."""
SOURCE_REQUIRED: Final = "LAE-SIDECAR-008"
"""422: a load needs exactly one of an uploaded ``file`` and a server ``path``."""
REBUILD_RUNNING: Final = "LAE-SIDECAR-015"
"""409: a QLever rebuild is before its swap (Step 2.18 §2.7); params ``rebuild_id``, ``phase``."""

NOT_A_RECORD: Final = "LAE-SIDECAR-010"
"""Report: the line is not a JSON object with a string ``id`` and a string ``type``."""
INVALID_ID: Final = "LAE-SIDECAR-011"
"""Report: an ``id`` in the record cannot be made a valid IRI; param: the ids."""
EXPANSION_FAILED: Final = "LAE-SIDECAR-012"
"""Report: ``lae.rdf.expand_to_ntriples`` refused the record."""
DUPLICATE_ID: Final = "LAE-SIDECAR-013"
"""Report: an earlier line of the file had the same root ``id``; the first one is kept."""
UNKNOWN_CLASS: Final = "LAE-SIDECAR-014"
"""Report: the root ``type`` is not a class of the pinned context."""

SIDECAR_CODES: Final = (
    UNKNOWN_DATASET,
    INVALID_VERSION,
    SOURCE_UNREADABLE,
    DATASET_BUSY,
    VERSION_ACTIVE,
    QLEVER_FAILED,
    NO_RECORDS,
    SOURCE_REQUIRED,
    REBUILD_RUNNING,
)
"""Every code the admin API answers with (English text in ``frontend/public/locales``)."""

REPORT_CODES: Final = (NOT_A_RECORD, INVALID_ID, EXPANSION_FAILED, DUPLICATE_ID, UNKNOWN_CLASS)
"""Codes of the per-record report lines of a load."""


class SidecarError(Exception):
    """A sidecar operation cannot run; ``code`` and ``params`` are the structured answer."""

    def __init__(self, code: str, params: Mapping[str, Any] | None = None) -> None:
        super().__init__(code, dict(params or {}))
        self.code = code
        self.params: dict[str, Any] = dict(params or {})


def check_dataset(dataset_id: str) -> str:
    """Return ``dataset_id`` if it names a sidecar dataset, else raise ``LAE-SIDECAR-001``."""
    if dataset_id not in SIDECAR_DATASET_IDS:
        raise SidecarError(
            UNKNOWN_DATASET, {"dataset_id": dataset_id, "allowed": list(SIDECAR_DATASET_IDS)}
        )
    return dataset_id


def check_version(version: str) -> str:
    """Return ``version`` if it is a usable version name, else raise ``LAE-SIDECAR-002``."""
    if not VERSION_PATTERN.fullmatch(version):
        raise SidecarError(INVALID_VERSION, {"version": version})
    return version


def version_graph(dataset_id: str, version: str) -> str:
    """The QLever graph of one version of a dataset: ``urn:graph:sidecar:<id>:<version>``."""
    return f"{GRAPH_PREFIX}{check_dataset(dataset_id)}:{check_version(version)}"


def sidecar_root(settings: Settings) -> Path:
    """``Settings.sidecar_dir``, else ``SIDECAR_DIR``."""
    return settings.sidecar_dir or SIDECAR_DIR


def dataset_dir(settings: Settings, dataset_id: str) -> Path:
    """The directory of one dataset under ``sidecar_root``."""
    return sidecar_root(settings) / check_dataset(dataset_id)


def nquads_path(settings: Settings, dataset_id: str, version: str) -> Path:
    """Where a load writes the N-Quads of ``version``."""
    return dataset_dir(settings, dataset_id) / f"{check_version(version)}.nq.gz"


def report_path(settings: Settings, dataset_id: str, version: str) -> Path:
    """Where a load writes the records it rejected."""
    return dataset_dir(settings, dataset_id) / f"{check_version(version)}.report.jsonl"


def inside_root(settings: Settings, path: Path) -> Path:
    """``path`` resolved, if it is a file inside ``sidecar_root``; else ``LAE-SIDECAR-003``.

    The admin API reads server-side files only from there, so it cannot be used to read any
    other file the ``api`` process can.
    """
    root = sidecar_root(settings).resolve()
    resolved = (root / path).resolve() if not path.is_absolute() else path.resolve()
    if not resolved.is_relative_to(root) or not resolved.is_file():
        raise SidecarError(SOURCE_UNREADABLE, {"path": str(path)})
    return resolved
