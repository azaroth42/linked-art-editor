"""Generates verify_1000.csv and verify_1000.json (contract 2.15 §5 test 45, the guide's Verify).

Run from the repository root and commit the output (it is deterministic):

    python3 backend/tests/batch/data/import/gen_verify_1000.py

1,000 data rows for ``class: HumanMadeObject`` (``verify_1000.yaml``), in a shuffled but fixed
order:

- 950 new records (no ``id``): ``Verify New NNNN``, ten of them titled ``Verify Dup NN`` (the test
  loads ten records with those titles first, so these ten have duplicate candidates);
- 40 updates of records the test loads first (``id`` = ``UPDATE_IDS``): ``Verify Updated NN``;
- 10 bad rows: 3 with a wrong field count (``LAE-IMPORT-010``), 2 with a height that is not a
  number (``LAE-IMPORT-011``), 3 naming no record (``LAE-IMPORT-012``) and 2 repeating the id of
  an earlier update row (``LAE-IMPORT-013``).

``verify_1000.json`` lists, by row ``seq`` (0-based data row), the update targets, the bad rows'
codes and the duplicate rows.

The test does not use these ids or titles verbatim: each run swaps every id for a fresh one and
tags every title (``test_import_verify.this_run``, #281), so its runs never share a record.
"""

from __future__ import annotations

import csv
import io
import json
import random
from pathlib import Path
from uuid import UUID

HERE = Path(__file__).parent
BASE_URI = "https://data.test/id/"  # tests.api.conftest.BASE_URI


def fixed_id(group: int, n: int) -> str:
    """A uuid7-shaped id that no other test mints (a fixed 2020 timestamp)."""
    return str(UUID(f"01700000-{group:04x}-7000-8000-{n:012x}"))


def main() -> None:
    rng = random.Random(2015)
    rows: list[tuple[str, list[str]]] = []  # (kind, cells)
    for n in range(940):
        rows.append(("new", ["", f"Verify New {n:04d}", f"{10 + n % 90}.5"]))
    for n in range(10):
        rows.append(("dup", ["", f"Verify Dup {n:02d}", "30"]))
    for n in range(40):
        rows.append(("update", [BASE_URI + fixed_id(1, n), f"Verify Updated {n:02d}", "40"]))
    for n in range(3):
        rows.append(("LAE-IMPORT-010", ["", f"Verify Bad Fields {n}", "1", "extra"]))
    for n in range(2):
        rows.append(("LAE-IMPORT-011", ["", f"Verify Bad Height {n}", "tall"]))
    for n in range(3):
        rows.append(("LAE-IMPORT-012", [BASE_URI + fixed_id(2, n), f"Verify Bad Id {n}", "1"]))
    rng.shuffle(rows)
    # Two rows repeating an update's id, each placed after that update row.
    updates = [seq for seq, (kind, _) in enumerate(rows) if kind == "update"]
    for n, seq in enumerate(updates[:2]):
        at = rng.randrange(seq + 1, len(rows) + 1)
        repeated = [rows[seq][1][0], f"Verify Bad Repeat {n}", "1"]
        rows.insert(at, ("LAE-IMPORT-013", repeated))
    assert len(rows) == 1000

    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(["id", "Title", "Height"])
    expected: dict[str, dict[str, str] | list[int]] = {"updates": {}, "bad": {}, "duplicates": []}
    seen: dict[str, int] = {}
    for seq, (kind, cells) in enumerate(rows):
        writer.writerow(cells)
        if kind == "update":
            seen.setdefault(cells[0], seq)
            expected["updates"][str(seq)] = cells[0]  # type: ignore[index]
        elif kind == "dup":
            expected["duplicates"].append(seq)  # type: ignore[union-attr]
        elif kind.startswith("LAE-"):
            expected["bad"][str(seq)] = kind  # type: ignore[index]
            if kind == "LAE-IMPORT-013":
                assert seen[cells[0]] < seq
    (HERE / "verify_1000.csv").write_text(out.getvalue(), encoding="utf-8")
    (HERE / "verify_1000.json").write_text(
        json.dumps(expected, indent=1, sort_keys=True) + "\n", encoding="utf-8"
    )


if __name__ == "__main__":
    main()
