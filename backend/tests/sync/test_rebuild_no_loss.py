"""No publish is lost across the swap (Step 2.18, contract §5 tests 34-35; §3.6 item 26).

Test 34 is one scripted run with every case of item 26; test 35 runs 40 fixed seeds of random
interleavings of publishes (some held open across a step), the worker's batches, the rebuild's
phases and replay passes, the swap, the worker on green, and (half the seeds) a rollback.
"""

from __future__ import annotations

import asyncio
import contextlib
import random
from collections.abc import AsyncIterator, Awaitable
from typing import Any
from uuid import UUID

import asyncpg
import pytest

from lae.api.curation import get_qlever
from lae.bootstrap.common import asyncpg_dsn
from lae.sync import rebuild
from lae.sync.active import IndexClients
from lae.sync.rebuild import RebuildPhase, RebuildState
from lae.sync.worker import Target, TargetChanged, _behind, catch_up, process_batch
from tests.curation.conftest import delete
from tests.publish.conftest import new_draft
from tests.sync.conftest import person, publish_ok
from tests.sync.rebuild_support import BLUE_PORT, World
from tests.sync.test_rebuild_build import until_waiting


@contextlib.asynccontextmanager
async def connection(db_url: str) -> AsyncIterator[asyncpg.Connection]:
    opened = await asyncpg.connect(asyncpg_dsn(db_url))
    try:
        yield opened
    finally:
        await opened.close()


class Held:
    """A publish of ``record_id`` whose transaction stays open after its outbox insert (its
    ``entity_labels`` upsert waits for a row lock held here) until ``release``."""

    def __init__(self, world: World, db_url: str) -> None:
        self.world = world
        self.db_url = db_url
        self.holder: asyncpg.Connection | None = None
        self.tx: Any = None
        self.publish: asyncio.Future[int] | None = None

    async def start(self, record_id: UUID, name: str, probe: asyncpg.Connection) -> None:
        self.holder = await asyncpg.connect(asyncpg_dsn(self.db_url))
        self.tx = self.holder.transaction()
        await self.tx.start()
        uri = await self.holder.fetchval("SELECT uri FROM records WHERE id = $1", record_id)
        await self.holder.execute("SELECT 1 FROM entity_labels WHERE uri = $1 FOR UPDATE", uri)
        self.publish = asyncio.ensure_future(self.world.edit(record_id, name))
        await until_waiting(probe, 1)

    async def release(self) -> None:
        assert self.holder is not None and self.publish is not None
        await self.tx.rollback()
        await self.publish
        await self.holder.close()


async def across(held: Held, step: Awaitable[Any]) -> Any:
    """Run ``step`` while ``held`` is open; release it once the step began (or ended)."""
    task = asyncio.ensure_future(step)
    for _ in range(20):
        if task.done():
            break
        await asyncio.sleep(0)
    await held.release()
    return await task


class Blue:
    """The worker as it runs: one target, followed after ``target_changed``."""

    def __init__(self, world: World) -> None:
        self.world = world
        self.target: Target | None = None

    async def batch(self) -> None:
        world = self.world
        if self.target is None:
            self.target = await world.target()
        for _ in range(5):
            if await _behind(world.conn):
                try:
                    await catch_up(world.conn, self.target)
                except TargetChanged:
                    self.target = await world.target(self.target)
                    continue
            result = await process_batch(world.conn, self.target)
            if result.outcome == "target_changed":
                self.target = await world.target(self.target)
                continue
            return


@pytest.fixture
def deletable(world: World) -> Any:
    """Deletes and merges go through the API, whose referrer check reads the active index."""
    app = world.app.app
    app.dependency_overrides[get_qlever] = lambda: IndexClients(world.settings, make=world.make)
    yield
    app.dependency_overrides.pop(get_qlever, None)


async def test_no_publish_is_lost_across_the_swap(
    world: World, db_url: str, deletable: None
) -> None:
    records: dict[str, UUID] = {}

    async def publish(key: str, name: str) -> None:
        records[key] = (await world.publish(name))[0]

    for key, name in (
        ("untouched", "Untouched Ude"),
        ("healed", "Healed Hale"),
        ("deleted", "Deleted Dent"),
        ("merge_source", "Merged Moss"),
        ("merge_target", "Merged Moss Target"),
        ("late", "Late Lowe"),
    ):
        await publish(key, name)
    never_id, _ = await new_draft(world.app, world.who, "Person", person("Never Neve"))
    records["never"] = never_id
    await world.sync()
    async with connection(db_url) as probe:
        # A late commit across the export: an open publish with an id below a done one.
        held = Held(world, db_url)
        await held.start(records["late"], "Late Lowe II", probe)
        await publish("done_meanwhile", "Done Meanwhile")
        await world.sync()
        state = await world.to_phase(RebuildPhase.EXPORTING)
        state = await across(held, world.step(state))
        assert state.phase == RebuildPhase.BUILDING
        # (W, R]: pending, done and failed events; a delete; a merge; a first publish.
        await publish("pending", "Pending Pugh")
        await publish("done", "Done Dunn")
        await world.sync()
        await world.edit(records["healed"], "Healed Hale II")
        await world.conn.execute(
            "UPDATE outbox_events SET status = 'failed', attempts = 5, last_error = 'x' "
            "WHERE record_id = $1 AND status = 'pending'",
            records["healed"],
        )
        response = await delete(world.app, world.who.headers, records["deleted"])
        assert response.status_code == 200, response.text
        from tests.merge.conftest import merge

        merged = await merge(world.app, world.who, records["merge_source"], records["merge_target"])  # type: ignore[arg-type]
        assert merged.status_code == 200, merged.text
        assert await publish_ok(world.app, world.who, never_id) == 1
        await world.sync()
        state = await world.step(state)  # build
        state = await world.step(state)  # start
        state = await world.step(state)  # replay pass
        # Pending at a replay pass and done on blue before the swap.
        await publish("pending_then_done", "Pending Then Done")
        state = await world.step(state)
        await world.sync()
        await world.edit(records["healed"], "Healed Hale III")  # heals the dead letter
        # A batch in flight to blue at the swap.
        await publish("in_flight", "In Flight Ivy")
        entered, release = asyncio.Event(), asyncio.Event()

        async def hold() -> None:
            entered.set()
            await release.wait()

        world.control.update_faults[BLUE_PORT] = lambda sparql: hold()
        async with connection(db_url) as worker:
            target = await world.target()
            sending = asyncio.ensure_future(process_batch(worker, target))
            await entered.wait()
            await world.swap(state)
            release.set()
            assert (await sending).outcome == "target_changed"
        del world.control.update_faults[BLUE_PORT]
    # After R: committed later, some done on green, some pending.
    await publish("after", "After Ames")
    await world.sync()
    await publish("after_pending", "After Pending")
    await world.sync()
    green = await world.active_store()
    await world.assert_exact(green, records.values())
    statuses = dict(
        await world.conn.fetch(
            "SELECT r.id, r.status::text FROM records r WHERE r.id = ANY($1::uuid[])",
            list(records.values()),
        )
    )
    assert statuses[records["deleted"]] == "deleted"
    assert statuses[records["merge_source"]] != "active"
    # Every done event's record is at its latest version in green.
    done = await world.conn.fetch(
        "SELECT DISTINCT e.record_id FROM outbox_events e JOIN records r ON r.id = e.record_id "
        "WHERE e.status = 'done' AND r.status = 'active'"
    )
    await world.assert_exact(green, [row[0] for row in done])
    untouched = await world.conn.fetchval(
        "SELECT count(*) FROM outbox_events WHERE record_id = $1 AND id > $2",
        records["untouched"],
        state.watermark,
    )
    assert untouched == 0


SEEDS = list(range(40))


async def _random_run(world: World, db_url: str, seed: int) -> None:
    rng = random.Random(seed)
    records: list[UUID] = []
    counter = 0

    async def new() -> None:
        nonlocal counter
        counter += 1
        records.append((await world.publish(f"Seed{seed} Person{counter}"))[0])

    async def edit() -> None:
        nonlocal counter
        counter += 1
        await world.edit(rng.choice(records), f"Seed{seed} Edit{counter}")

    for _ in range(2):
        await new()
    await world.sync()
    blue = Blue(world)
    state: RebuildState = await world.request()
    passes = 0
    swapped = False
    rolled_back = not rng.random() < 0.5  # half the seeds roll back
    after_swap = 0
    async with connection(db_url) as probe:
        for _ in range(200):
            if swapped and after_swap >= 6:
                break
            action = rng.choices(["new", "edit", "held", "batch", "step"], weights=[3, 3, 1, 2, 3])[
                0
            ]
            if action == "new":
                await new()
            elif action == "edit":
                await edit()
            elif action == "batch":
                await blue.batch()
            else:
                held: Held | None = None
                if action == "held":
                    held = Held(world, db_url)
                    counter += 1
                    await held.start(rng.choice(records), f"Seed{seed} Held{counter}", probe)

                async def step() -> None:
                    nonlocal state, passes, swapped
                    if swapped:
                        await blue.batch()
                        return
                    if state.phase != RebuildPhase.REPLAYING:
                        state = await world.step(state)
                        return
                    if passes > 0 and rng.random() < 0.4:
                        await world.swap(state)
                        swapped = True
                        return
                    state = await world.step(state)
                    passes += 1

                if held is not None:
                    await across(held, step())
                else:
                    await step()
            if swapped:
                after_swap += 1
        assert swapped, f"seed {seed} never swapped"
        if not rolled_back:
            await new()
            await blue.batch()
            await rebuild.rollback(
                world.conn, world.settings, world.control, actor=None, make_client=world.make
            )
            await edit()
            await new()
            await blue.batch()
    await world.sync()
    await world.assert_exact(await world.active_store(), records)


@pytest.mark.parametrize("seed", SEEDS)
async def test_randomized_schedules_lose_no_publish(world: World, db_url: str, seed: int) -> None:
    await _random_run(world, db_url, seed)
