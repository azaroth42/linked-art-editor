"""Issue #364: what ``check_ranges`` accepts, the browser's Yjs reads, and reads as the server does.

Random "any" values and subdocument options, most of them near the two limits, go through the walk
and then through the real Yjs (``scripts/crdt/yjs_reads.mjs``). Needs ``node`` and
``frontend/node_modules``, like ``test_y_websocket.py``. ``LAE_FUZZ_SEED`` and ``LAE_FUZZ_RUNS``
make it longer.
"""

from __future__ import annotations

import asyncio
import base64
import json
import os
import random
import shutil
from collections import Counter
from pathlib import Path
from typing import Any

import pytest
from pycrdt import Doc, Map

from lae.crdt.protocol import ProtocolError, check_update
from tests.crdt.helpers import (
    HOSTILE_CLIENT,
    any_integer,
    any_string,
    crafted_update,
    root_item,
    section,
    subdocument,
    var_string,
    var_uint,
)

REPO = Path(__file__).resolve().parents[3]
SCRIPT = REPO / "scripts/crdt/yjs_reads.mjs"
NODE = shutil.which("node")
SEED = int(os.environ.get("LAE_FUZZ_SEED", "1"))
RUNS = int(os.environ.get("LAE_FUZZ_RUNS", "3000"))

pytestmark = pytest.mark.skipif(
    NODE is None or not (REPO / "frontend/node_modules/yjs").exists(),
    reason="needs node and frontend/node_modules (corepack pnpm install in frontend/)",
)


def integer(rng: random.Random) -> int:
    near = 2 ** rng.choice([6, 7, 31, 32, 47, 48, 52, 53, 53, 53, 54, 55, 56, 60, 62])
    return rng.choice([1, -1]) * (near + rng.randint(-3, 3))


KEYS = ["k", "guid", "gc", "meta", "autoLoad", "shouldLoad", "collectionid", "gcFilter"]
"""Object keys: Yjs builds a subdocument from its options with ``{guid, ...options}``."""


def value(rng: random.Random, depth: int = 0) -> bytes:
    """One "any" value; an integer more often than not."""
    kind = rng.randrange(12 if depth < 3 else 9)
    if kind < 6:
        return any_integer(integer(rng))
    if kind == 6:
        return bytes([rng.choice([0x78, 0x79, 0x7E, 0x7F])])  # true, false, null, undefined
    if kind == 7:
        return any_string(rng.choice(["", "a", "é😀"]))
    if kind == 8:
        return b"\x7a" + rng.randbytes(8)  # bigint
    count = rng.randrange(3)
    if kind == 9:
        return b"\x75" + var_uint(count) + b"".join(value(rng, depth + 1) for _ in range(count))
    keys = rng.sample(KEYS, count)
    fields = (var_string(key) + value(rng, depth + 1) for key in keys)
    return b"\x76" + var_uint(count) + b"".join(fields)


async def read_by_yjs(updates: list[bytes]) -> list[dict[str, Any]]:
    assert NODE is not None
    process = await asyncio.create_subprocess_exec(
        NODE, str(SCRIPT), stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE
    )
    lines = b"".join(base64.b64encode(update) + b"\n" for update in updates)
    stdout, _ = await asyncio.wait_for(process.communicate(lines), 300)
    assert process.returncode == 0
    return [json.loads(line) for line in stdout.splitlines()]


async def test_yjs_reads_what_the_walk_accepts() -> None:
    rng = random.Random(SEED)
    accepted: list[bytes] = []
    numbers: list[tuple[bytes, int]] = []
    refused: list[bytes] = []
    refused_numbers: list[tuple[bytes, int]] = []
    for _ in range(RUNS):
        number = integer(rng)
        plain = crafted_update(section(HOSTILE_CLIENT, 0, root_item("n", any_integer(number))))
        for update in (
            plain,
            crafted_update(section(HOSTILE_CLIENT, 0, root_item("v", value(rng)))),
            crafted_update(section(HOSTILE_CLIENT, 0, subdocument(value(rng)))),
        ):
            try:
                check_update(update)
            except ProtocolError:
                refused.append(update)
                if update is plain:
                    refused_numbers.append((update, number))
            else:
                accepted.append(update)
                if update is plain:
                    numbers.append((update, number))
    exercised = (accepted, numbers, refused, refused_numbers)
    assert min(len(cases) for cases in exercised) > RUNS / 10  # both sides of both limits

    for update, answer in zip(accepted, await read_by_yjs(accepted), strict=True):
        assert "error" not in answer, (update.hex(), answer)
    for (update, number), answer in zip(
        numbers, await read_by_yjs([update for update, _ in numbers]), strict=True
    ):
        doc: Doc[Any] = Doc()
        doc.apply_update(update)
        assert int(doc.get("record", type=Map)["n"]) == number == int(answer["values"]["n"])
    # And the other way round: every integer refused is one Yjs throws on or holds as a float
    # beyond ``Number.MAX_SAFE_INTEGER``, most of them rounded to another number.
    failures: Counter[str] = Counter()
    for (update, number), answer in zip(
        refused_numbers, await read_by_yjs([update for update, _ in refused_numbers]), strict=True
    ):
        if "error" in answer:
            assert answer["error"] == "Integer out of Range", (update.hex(), answer)
            failures["throws"] += 1
        else:
            read = int(answer["values"]["n"])
            assert abs(read) > 2**53 - 1, (update.hex(), answer)
            failures["rounds" if read != number else "exact by chance"] += 1
    assert failures["throws"] > 0 and failures["rounds"] > 0, failures


async def test_yjs_does_not_read_what_the_issue_names() -> None:
    """If this fails, Yjs has changed, and the walk refuses more than it has to."""
    answers = await read_by_yjs(
        [
            crafted_update(section(HOSTILE_CLIENT, 0, item))
            for item in (
                root_item("n", any_integer(2**60 - 2)),
                subdocument(b"\x7e"),
                root_item("n", any_integer(2**53 + 1)),
            )
        ]
    )
    assert answers[0] == {"error": "Integer out of Range"}
    assert "shouldLoad" in answers[1]["error"]
    assert answers[2] == {"values": {"n": str(2**53)}}  # rounded without a word
