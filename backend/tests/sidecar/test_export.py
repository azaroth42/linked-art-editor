"""``lae bootstrap export-nt`` carries the loaded sidecar versions into a rebuilt index."""

from __future__ import annotations

import gzip
from pathlib import Path

import pytest

from lae.bootstrap.aat import load_aat_labels
from lae.bootstrap.export import export_nt
from lae.settings import Settings
from lae.sidecar.datasets import nquads_path, version_graph
from lae.sidecar.ingest import ingest
from tests.bootstrap.conftest import bootstrap_settings  # noqa: F401 - fixture
from tests.sidecar.conftest import ULAN, person, write_jsonl


@pytest.mark.parametrize("suffix", [".nt", ".nt.gz"])
async def test_export_appends_each_live_versions_quads(
    bootstrap_settings: Settings,  # noqa: F811 - fixture
    tmp_path: Path,
    suffix: str,
) -> None:
    settings = bootstrap_settings.model_copy(update={"sidecar_dir": tmp_path / "sidecars"})
    csv_path = tmp_path / "aat.csv"
    csv_path.write_text("aat_code,preferred_name\n300033618,paintings\n", encoding="utf-8")
    await load_aat_labels(csv_path, settings=settings, report_path=tmp_path / "a.jsonl")
    source = write_jsonl(tmp_path / "ulan.jsonl", person("500011051", "Rembrandt"))
    manifest = await ingest("ulan", source, "v1", settings=settings)

    out = tmp_path / f"export{suffix}"
    summary = await export_nt(out, settings=settings, workers=1, batch=2)

    nquads = nquads_path(settings, "ulan", "v1")
    assert summary["sidecar_graphs"] == {"ulan": str(nquads)}
    # The AAT CSV rows (no live AAT version) are still written as label quads; ULAN's rows are
    # not, because its version's own quads are copied.
    assert summary["sidecar_rows"] == 1
    raw = out.read_bytes()
    lines = (gzip.decompress(raw) if suffix.endswith(".gz") else raw).decode().splitlines()
    ulan = [line for line in lines if line.endswith(f"<{version_graph('ulan', 'v1')}> .")]
    assert len(ulan) == manifest["triples"]
    assert any(line.startswith(f"<{ULAN}500011051> ") for line in ulan)
    assert any(line.endswith("<urn:graph:sidecar:aat> .") for line in lines)
