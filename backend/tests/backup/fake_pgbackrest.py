#!/usr/bin/env python3
"""A stand-in for ``pgbackrest`` in tests and the e2e stack (standard library only).

It records each call's arguments as one JSON line in ``$FAKE_PGBACKREST_DIR/calls.jsonl`` and
simulates the commands ``lae.backup`` runs, keeping its "repository" in
``$FAKE_PGBACKREST_DIR/backups.json``:

- ``backup``: adds a backup (an ``incr`` or ``diff`` without a full becomes a full, as
  pgBackRest does) with the ``--annotation``; prints pgBackRest-like lines.
- ``info --output=json``: the stanza with its backups, in pgBackRest's JSON shape.
- ``repo-get backup/<stanza>/<label>/backup.manifest``: a manifest text for a known label.
- ``restore``: copies ``$FAKE_PGBACKREST_TEMPLATE`` (a stopped PostgreSQL data directory) into
  ``--pg1-path``.

``FAKE_PGBACKREST_FAIL=<command>`` makes that command fail; ``FAKE_PGBACKREST_SLEEP=<command>:<s>``
makes it sleep first; ``FAKE_PGBACKREST_ECHO=<text>`` makes ``backup`` print lines that carry
the text as a cipher passphrase and an S3 secret (the job log must redact them).
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path


def state_dir() -> Path:
    path = Path(os.environ.get("FAKE_PGBACKREST_DIR") or Path(tempfile.gettempdir(), "fake-pgbr"))
    path.mkdir(parents=True, exist_ok=True)
    return path


def parse(argv: list[str]) -> tuple[dict[str, str], list[str]]:
    options: dict[str, str] = {}
    positional: list[str] = []
    for arg in argv:
        if arg.startswith("--"):
            key, _, value = arg[2:].partition("=")
            options[key] = value
        else:
            positional.append(arg)
    return options, positional


def load(path: Path) -> list[dict[str, object]]:
    return json.loads(path.read_text()) if path.exists() else []


def new_label(backups: list[dict[str, object]], kind: str) -> str:
    stamp = datetime.now(UTC)
    taken = {str(b["label"]) for b in backups}
    while True:
        text = stamp.strftime("%Y%m%d-%H%M%S")
        fulls = [str(b["label"]) for b in backups if b["type"] == "full"]
        label = text + "F" if kind == "full" else f"{fulls[-1][:16]}F_{text}{kind[0].upper()}"
        if label not in taken:
            return label
        stamp += timedelta(seconds=1)


def main() -> int:
    options, positional = parse(sys.argv[1:])
    directory = state_dir()
    with (directory / "calls.jsonl").open("a") as calls:
        calls.write(json.dumps(sys.argv[1:]) + "\n")
    command = positional[0] if positional else ""
    sleep = os.environ.get("FAKE_PGBACKREST_SLEEP", "")
    if sleep.partition(":")[0] == command:
        time.sleep(float(sleep.partition(":")[2]))
    if os.environ.get("FAKE_PGBACKREST_FAIL") == command:
        print(f"ERROR: [099]: {command} failed (simulated)", file=sys.stderr)
        return 99
    stanza = options.get("stanza", "")
    store = directory / "backups.json"
    backups = load(store)
    if command == "version":
        print("pgBackRest 2.57.0")
        return 0
    if command == "backup":
        kind = options.get("type", "incr")
        print(f"P00   INFO: backup command begin 2.57.0: --stanza={stanza} --type={kind}")
        echo = os.environ.get("FAKE_PGBACKREST_ECHO")
        if echo:
            print(f"P00  DEBUG: repo1-cipher-pass={echo}")
            print(f"PGBACKREST_REPO1_S3_KEY_SECRET={echo} --repo1-s3-key={echo}", file=sys.stderr)
        if kind != "full" and not any(b["type"] == "full" for b in backups):
            print(f"P00   WARN: no prior backup exists, {kind} backup has been changed to full")
            kind = "full"
        label = new_label(backups, kind)
        key, _, value = options.get("annotation", "").partition("=")
        now = int(time.time())
        backups.append(
            {
                "label": label,
                "type": kind,
                "timestamp": {"start": now - 1, "stop": now},
                "info": {"size": 1000, "delta": 1000, "repository": {"size": 300, "delta": 300}},
                "archive": {
                    "start": "000000010000000000000002",
                    "stop": "000000010000000000000002",
                },
                "database": {"id": 1, "repo-key": 1},
                "annotation": {key: value} if key else {},
                "error": False,
            }
        )
        store.write_text(json.dumps(backups))
        print(f"P00   INFO: new backup label = {label}")
        print("P00   INFO: backup command end: completed successfully")
        return 0
    if command == "info":
        answer = [
            {
                "name": stanza,
                "backup": backups,
                "status": {"code": 0, "message": "ok"},
                "repo": [{"key": 1, "cipher": "none"}],
            }
        ]
        print(json.dumps(answer))
        return 0
    if command == "repo-get":
        target = positional[1] if len(positional) > 1 else ""
        for backup in backups:
            if target == f"backup/{stanza}/{backup['label']}/backup.manifest":
                print(
                    f'[backup]\nbackup-label="{backup["label"]}"\n[target:file]\npg_data/PG_VERSION={{}}'
                )
                return 0
        print(f"ERROR: [055]: unable to open missing file '{target}'", file=sys.stderr)
        return 55
    if command == "restore":
        target = Path(options["pg1-path"])
        template = os.environ.get("FAKE_PGBACKREST_TEMPLATE")
        label = options.get("set")
        print(f"P00   INFO: restore command begin 2.57.0: --pg1-path={target} --set={label}")
        if template:
            shutil.copytree(template, target, dirs_exist_ok=True, symlinks=True)
            target.chmod(0o700)
        print("P00   INFO: restore command end: completed successfully")
        return 0
    print(f"ERROR: [031]: invalid command '{command}'", file=sys.stderr)
    return 31


if __name__ == "__main__":
    raise SystemExit(main())
