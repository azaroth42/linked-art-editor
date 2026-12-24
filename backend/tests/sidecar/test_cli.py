"""``lae sidecar``: convert, load, list and unload from the command line (no network)."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Iterator
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from lae.cli import main
from lae.settings import get_settings
from tests.sidecar.conftest import empty_sidecars, person, write_jsonl
from tests.sidecar.test_geonames import fixtures


@pytest.fixture
def environment(db_url: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """``lae`` on the test database with ``LAE_SIDECAR_DIR`` in the temporary directory."""

    async def empty() -> None:
        engine = create_async_engine(db_url, poolclass=NullPool)
        try:
            await empty_sidecars(engine)
        finally:
            await engine.dispose()

    monkeypatch.setenv("LAE_DATABASE_URL", db_url)
    monkeypatch.setenv("LAE_SIDECAR_DIR", str(tmp_path / "sidecars"))
    monkeypatch.delenv("LAE_QLEVER_URL", raising=False)
    get_settings.cache_clear()
    asyncio.run(empty())
    try:
        yield tmp_path / "sidecars"
    finally:
        asyncio.run(empty())
        get_settings.cache_clear()


def summary(capsys: pytest.CaptureFixture[str]) -> dict:
    """The indented JSON summary at the end of stdout (log lines may come before it)."""
    out = capsys.readouterr().out
    value: dict = json.loads(out[out.rindex("\n{\n") + 1 :] if not out.startswith("{\n") else out)
    return value


def audit_actions(db_url: str, after_id: int) -> list[tuple[int, str]]:
    """``(id, action)`` of the ``ulan`` rows of ``admin_audit_log`` after ``after_id``."""

    async def read() -> list[tuple[int, str]]:
        engine = create_async_engine(db_url, poolclass=NullPool)
        try:
            async with engine.connect() as conn:
                rows = await conn.execute(
                    text(
                        "SELECT id, action FROM admin_audit_log"
                        " WHERE target = 'ulan' AND id > :after ORDER BY id"
                    ),
                    {"after": after_id},
                )
                return [(row.id, row.action) for row in rows]
        finally:
            await engine.dispose()

    return asyncio.run(read())


def test_load_list_and_unload(
    environment: Path, db_url: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    start = max((row_id for row_id, _ in audit_actions(db_url, 0)), default=0)
    source = write_jsonl(tmp_path / "ulan.jsonl", person("1", "One"), person("2", "Two"))
    assert main(["sidecar", "load", "ulan", str(source), "--version", "v1"]) == 0
    loaded = summary(capsys)
    assert loaded["entities"] == 2 and loaded["graph_built"] is False

    assert main(["sidecar", "load", "ulan", str(source), "--version", "v1"]) == 1
    assert "LAE-SIDECAR-005" in capsys.readouterr().err

    assert main(["sidecar", "list"]) == 0
    listed = summary(capsys)
    assert json.dumps(listed).count('"active"') == 1

    assert main(["sidecar", "unload", "ulan"]) == 0
    assert summary(capsys)["status"] == "unloaded"

    # Since Step 2.17 the audit entries are stored rows (the refused second load wrote none).
    actions = [action for _, action in audit_actions(db_url, start)]
    assert "sidecar.load" in actions and "sidecar.unload" in actions


def test_no_graph_tells_the_operator_that_the_index_lacks_the_dataset(
    environment: Path,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Nothing listens there: any request would fail the load with LAE-SIDECAR-006.
    monkeypatch.setenv("LAE_QLEVER_URL", "http://127.0.0.1:1")
    get_settings.cache_clear()
    source = write_jsonl(tmp_path / "ulan.jsonl", person("1", "One"))
    argv = ["sidecar", "load", "ulan", str(source), "--version", "v1"]
    assert main(argv) == 1
    assert "LAE-SIDECAR-006" in capsys.readouterr().err

    assert main([*argv, "--no-graph"]) == 0
    captured = capsys.readouterr()
    assert '"graph_built": false' in captured.out
    assert "NOT in the QLever index" in captured.err and "lae qlever rebuild" in captured.err

    assert main(["sidecar", "list"]) == 0
    ulan = next(row for row in summary(capsys)["datasets"] if row["id"] == "ulan")
    assert ulan["in_index"] is False


def test_geonames_files_convert_to_jsonl(
    environment: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    places, names, hierarchy = fixtures(tmp_path)
    out = tmp_path / "geonames.jsonl"
    argv = ["sidecar", "geonames", str(places), "--out", str(out)]
    assert main([*argv, "--alternate-names", str(names), "--hierarchy", str(hierarchy)]) == 0
    assert summary(capsys)["written"] == 2
    assert len(out.read_text().splitlines()) == 2
    assert main(["sidecar", "geonames", str(tmp_path / "missing.txt"), "--out", str(out)]) == 1
