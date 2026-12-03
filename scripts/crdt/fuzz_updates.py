"""Generate the fuzz regression corpus of ``crdt-ws``'s projectability check (issue #215).

Re-creates the Step 1.8 fuzz run (``docs/questions.md``, Step 1.8 item 8): a hydrated
``HumanMadeObject`` with a name, a statement and a classification; seed updates made on a
replica with ``lae.projection.ops`` (add a name, add a reference, set a plain value, insert into
a ``Text``, remove an entry); each mutation changes 1 to 3 bytes of a seed (flip a bit,
overwrite, insert, delete, splice 4 bytes of another seed). The full-state seed is left out of
the mutation pool to keep the fixture small. Every mutation that decodes (``check_update``) and
is not empty is classified against a fresh copy of the base document:

- ``not-applicable``: ``Doc.apply_update`` raises (it may have changed the copy part-way);
- ``incomplete``: part of the update depends on something the base does not have
  (``lae.crdt.protocol.is_integrated``; ``pending`` is true exactly for these). The room checks
  this before the projection (contract 1.8b §2.2, amended after the review of PR #225);
- the value of ``lae.crdt.projectable.refusal_reason`` (in practice ``LAE-PROJ-005``);
- ``accept``: the copy stays projectable.

Writes ``backend/tests/crdt/fixtures/fuzz_updates.json`` (``--out``): the base state and the
cases as base64 (hydration draws a random Yjs client id, so the bytes only fit this base), with
every ``not-applicable`` case, the first 200 cases of any other refusal (``incomplete``
included) and the first 40 ``accept`` cases. Generated once and committed; CI does not regenerate it. A ``pycrdt`` upgrade
that changes a classification fails ``test_the_fixture_is_classified_as_recorded``; regenerate
the file knowingly then. Run from the repository root:

    uv run --project backend python scripts/crdt/fuzz_updates.py [--seed 1] [--mutations 30000]
"""

from __future__ import annotations

import argparse
import base64
import json
import random
from collections import Counter
from collections.abc import Callable
from importlib.metadata import version
from pathlib import Path
from typing import Any

try:
    from pycrdt import Doc, Map, Text

    from lae.crdt.projectable import refusal_reason
    from lae.crdt.protocol import EMPTY_UPDATE, ProtocolError, check_update, is_integrated
    from lae.projection import hydrate, ops
except ModuleNotFoundError as exc:  # pragma: no cover - wrong interpreter
    raise SystemExit(
        f"{exc}. Run with the backend environment: "
        "uv run --project backend python scripts/crdt/fuzz_updates.py"
    ) from exc

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_OUT = REPO_ROOT / "backend/tests/crdt/fixtures/fuzz_updates.json"
NOT_APPLICABLE = "not-applicable"
INCOMPLETE = "incomplete"
ACCEPT = "accept"
KEEP_REFUSED = 200
KEEP_ACCEPTED = 40
LABEL_LANGUAGE = "en"

URI = "http://localhost:8000/id/0192f0c1-0000-7000-8000-000000000001"
RECORD: dict[str, Any] = {
    "@context": "https://linked.art/ns/v1/linked-art.json",
    "id": URI,
    "type": "HumanMadeObject",
    "_label": "First name",
    "identified_by": [{"type": "Name", "content": "First name"}],
    "referred_to_by": [{"type": "LinguisticObject", "content": "A statement"}],
    "classified_as": [{"id": "http://vocab.getty.edu/aat/300033618", "type": "Type"}],
}


def change(replica: Doc[Any], edit: Callable[[Doc[Any]], object]) -> bytes:
    """Run ``edit`` on ``replica`` and return the update it produced."""
    before = replica.get_state()
    edit(replica)
    return replica.get_update(before)


def seeds(base: Doc[Any]) -> list[bytes]:
    """Real edits of the base document, made one after the other on a replica."""
    replica: Doc[Any] = Doc()
    replica.apply_update(base.get_update())
    record = replica.get("record", type=Map)
    out = [
        change(
            replica,
            lambda d: ops.add_node(d, "identified_by", {"type": "Name", "content": "Second"}),
        ),
        change(
            replica,
            lambda d: ops.add_reference(
                d, "classified_as", "http://vocab.getty.edu/aat/300015050", "Type"
            ),
        ),
        change(replica, lambda d: record.__setitem__("dimension", "plain")),
    ]
    statement = ops.get_path(replica, "referred_to_by.content")[0]
    assert isinstance(statement, Text)
    out.append(change(replica, lambda d: statement.insert(0, "Hello ")))
    key, _entry = ops.list_entries(replica, "identified_by")[0]
    out.append(change(replica, lambda d: ops.remove_entry(d, "identified_by", key)))
    return [seed for seed in out if seed and seed != EMPTY_UPDATE]


def mutate(rng: random.Random, data: bytes, pool: list[bytes]) -> bytes:
    """Change 1 to 3 bytes of ``data``."""
    out = bytearray(data)
    for _ in range(rng.randint(1, 3)):
        if not out:
            break
        op = rng.randrange(5)
        i = rng.randrange(len(out))
        if op == 0:
            out[i] ^= 1 << rng.randrange(8)
        elif op == 1:
            out[i] = rng.randrange(256)
        elif op == 2:
            out.insert(i, rng.randrange(256))
        elif op == 3:
            del out[i]
        else:
            other = rng.choice(pool)
            j = rng.randrange(len(other))
            out[i : i + 4] = other[j : j + 4]
    return bytes(out)


def classify(state: bytes, update: bytes) -> tuple[str, bool]:
    """``(expect, pending)`` of ``update`` applied to a fresh copy of the base ``state``."""
    doc: Doc[Any] = Doc()
    doc.apply_update(state)
    try:
        doc.apply_update(update)
    except (KeyboardInterrupt, SystemExit):
        raise
    except BaseException:  # noqa: BLE001 - pyo3's PanicException is a BaseException
        return NOT_APPLICABLE, False
    if not is_integrated(doc, update):
        return INCOMPLETE, True
    reason = refusal_reason(doc, LABEL_LANGUAGE)
    return (ACCEPT if reason is None else reason), False


def b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--mutations", type=int, default=30_000)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = parser.parse_args(argv)

    base = hydrate(RECORD, URI)
    state = base.get_update()
    pool = seeds(base)
    rng = random.Random(args.seed)
    stats: Counter[str] = Counter()
    kept: Counter[str] = Counter()
    seen: set[bytes] = set()
    cases: list[dict[str, Any]] = []
    for _ in range(args.mutations):
        update = mutate(rng, rng.choice(pool), pool)
        try:
            check_update(update)
        except ProtocolError:
            stats["rejected by check_update"] += 1
            continue
        if update == EMPTY_UPDATE:
            stats["empty"] += 1
            continue
        expect, pending = classify(state, update)
        stats[expect] += 1
        if update in seen:
            continue
        limit = (
            None
            if expect == NOT_APPLICABLE
            else KEEP_ACCEPTED
            if expect == ACCEPT
            else KEEP_REFUSED
        )
        if limit is not None and kept[expect] >= limit:
            continue
        seen.add(update)
        kept[expect] += 1
        cases.append({"update": b64(update), "expect": expect, "pending": pending})

    fixture = {
        "seed": args.seed,
        "mutations": args.mutations,
        "pycrdt": version("pycrdt"),
        "base": b64(state),
        "cases": cases,
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(fixture, indent=1) + "\n")
    for outcome, count in sorted(stats.items()):
        print(f"{outcome:40} {count:6}")
    print(f"kept: {dict(sorted(kept.items()))}")
    print(f"wrote {args.out} ({args.out.stat().st_size} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
