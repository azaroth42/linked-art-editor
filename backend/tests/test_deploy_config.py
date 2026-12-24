"""Consistency checks for the native deployment files under ``deploy/``."""

import configparser
import os
import re
import subprocess
from pathlib import Path

from lae.bootstrap.index import QLEVERFILE
from lae.cli import COMMANDS

DEPLOY = Path(__file__).resolve().parents[2] / "deploy"

# CLI sub-commands that are long-running processes (the others are one-shot tools).
PROCESSES = {"api", "crdt-ws", "sync-worker", "scheduler"}


def _procfile_entries() -> dict[str, str]:
    entries = {}
    for line in (DEPLOY / "Procfile").read_text().splitlines():
        match = re.match(r"^([A-Za-z0-9_-]+):\s*(.+)$", line)
        if match:
            entries[match.group(1)] = match.group(2)
    return entries


def test_procfile_runs_each_process_by_its_cli_name() -> None:
    entries = _procfile_entries()
    assert set(entries) == PROCESSES
    assert PROCESSES <= set(COMMANDS)
    for name, command in entries.items():
        assert command == f"uv run --project backend lae {name}"


def test_every_process_has_a_systemd_unit() -> None:
    for name in PROCESSES:
        unit = (DEPLOY / "systemd" / f"lae-{name}.service").read_text()
        assert re.search(rf"^ExecStart=\S*/lae {name}$", unit, re.MULTILINE), name
    qlever_unit = (DEPLOY / "systemd" / "qlever.service").read_text()
    assert "deploy/Qleverfile start --run-in-foreground" in qlever_unit


def test_qleverfile_fixed_settings() -> None:
    # Raw parsing: the $$(...) values are evaluated by qlever-control, not here.
    qleverfile = configparser.RawConfigParser()
    qleverfile.read(DEPLOY / "Qleverfile")
    assert qleverfile.get("data", "name") == "lae"
    # No text index and no has-word triples (ADR-0074). qlever-control takes any value of the
    # second as true, ``false`` too, so the option must not be there at all.
    assert qleverfile.get("index", "text_index") == "none"
    assert not qleverfile.has_option("index", "add_has_word_triples")
    assert qleverfile.get("server", "persist_updates") == "true"  # decision A14
    assert qleverfile.get("runtime", "system") == "native"
    assert "QLEVER_PORT:-7010" in qleverfile.get("server", "port")
    assert "LAE_QLEVER_ACCESS_TOKEN" in qleverfile.get("server", "access_token")


# option: (variable, default)
QLEVER_INDEX = {"vocabulary_type": ("QLEVER_VOCABULARY_TYPE", "on-disk-compressed")}
QLEVER_SIZES = {
    "num_threads": ("QLEVER_NUM_THREADS", "14"),
    "memory_for_queries": ("QLEVER_MEMORY_FOR_QUERIES", "32G"),
    "cache_max_size": ("QLEVER_CACHE_MAX_SIZE", "16G"),
    "cache_max_size_single_entry": ("QLEVER_CACHE_MAX_SIZE_SINGLE_ENTRY", "4G"),
    "cache_max_num_entries": ("QLEVER_CACHE_MAX_NUM_ENTRIES", "10000"),
}


def test_qlever_sizes_come_from_the_environment() -> None:
    """Evaluated by the shell, as qlever-control does with ``$$(...)`` values."""
    qleverfile = configparser.RawConfigParser()
    qleverfile.read(DEPLOY / "Qleverfile")
    clean = {k: v for k, v in os.environ.items() if not k.startswith("QLEVER_")}
    for option, (variable, default) in {**QLEVER_INDEX, **QLEVER_SIZES}.items():
        section = "index" if option in QLEVER_INDEX else "server"
        command = "echo " + qleverfile.get(section, option).replace("$$", "$")
        for env, expected in ((clean, default), ({**clean, variable: "3"}, "3")):
            result = subprocess.run(command, shell=True, env=env, capture_output=True, text=True)
            assert result.stdout.strip() == expected, option


def test_a_rebuild_uses_the_same_qleverfile_and_open_file_limit() -> None:
    """The index a rebuild starts gets the sizes and the limits of ``qlever.service``."""
    assert QLEVERFILE == DEPLOY / "Qleverfile"
    for unit in ("qlever.service", "lae-scheduler.service"):
        text = (DEPLOY / "systemd" / unit).read_text()
        assert "EnvironmentFile=/etc/lae/lae.env" in text, unit
        assert "LimitNOFILE=1048576" in text, unit


def test_postgres_init_creates_required_extensions() -> None:
    sql = (DEPLOY / "postgres" / "init.sql").read_text()
    for extension in ("vector", "pg_trgm", "btree_gin"):
        assert f"CREATE EXTENSION IF NOT EXISTS {extension};" in sql
