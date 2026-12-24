"""The cache, the shared queries and the gate of ``lae.search.facets`` (contract 2.20d §2.8,
tests 24 and 25), with neither Postgres nor QLever."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from lae.search.facets import (
    CACHE_SIZE,
    CACHE_TTL_S,
    NobodyWaitsError,
    QueryCache,
    SharedQueries,
)
from lae.sync.qlever_client import QLeverError


class Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


class Client:
    """A ``QLeverClient`` whose queries wait for ``open``."""

    def __init__(self, base_url: str = "http://qlever.test") -> None:
        self.base_url = base_url
        self.asked: list[str] = []
        self.running = 0
        self.most_running = 0
        self.fail = False
        self.open = asyncio.Event()
        self.open.set()

    async def query(self, sparql: str) -> list[dict[str, Any]]:
        self.asked.append(sparql)
        self.running += 1
        self.most_running = max(self.most_running, self.running)
        try:
            await self.open.wait()
        finally:
            self.running -= 1
        if self.fail:
            raise QLeverError("down")
        return [{"q": sparql}]


async def here() -> bool:
    return False


async def gone() -> bool:
    return True


def ask(
    shared: SharedQueries,
    client: Client,
    sparql: str,
    caller: Any = here,
    generation: int = 1,
    gated: bool = True,
) -> asyncio.Task[Any]:
    return asyncio.ensure_future(
        shared.ask(client, generation, sparql, caller, gated=gated)  # type: ignore[arg-type]
    )


async def settle() -> None:
    for _ in range(20):
        await asyncio.sleep(0)


def test_the_cache_drops_the_least_recently_used_entry() -> None:
    cache = QueryCache(maxsize=2)
    cache.put("a", [{"n": 1}])
    cache.put("b", [{"n": 2}])
    assert cache.get("a") == [{"n": 1}]  # "a" is now the most recent
    cache.put("c", [{"n": 3}])
    assert cache.get("b") is None
    assert cache.get("a") == [{"n": 1}] and cache.get("c") == [{"n": 3}]
    assert len(cache) == 2


def test_cache_entries_expire_after_a_minute() -> None:
    assert (CACHE_SIZE, CACHE_TTL_S) == (2_000, 60)
    clock = Clock()
    cache = QueryCache(clock=clock)
    cache.put("a", [])
    clock.now = 60
    assert cache.get("a") == []
    clock.now = 60.5
    assert cache.get("a") is None
    assert len(cache) == 0


async def test_answers_are_kept_by_generation_url_and_text() -> None:
    shared, client = SharedQueries(4), Client()
    for _ in range(2):
        assert await ask(shared, client, "q") == [{"q": "q"}]
    assert client.asked == ["q"]
    await ask(shared, client, "q", generation=2)  # a swap or a rollback
    assert client.asked == ["q", "q"]
    other = Client("http://other.test")
    await ask(shared, other, "q")
    assert other.asked == ["q"]


async def test_failures_are_not_kept() -> None:
    shared, client = SharedQueries(4), Client()
    client.fail = True
    with pytest.raises(QLeverError):
        await ask(shared, client, "q")
    client.fail = False
    assert await ask(shared, client, "q") == [{"q": "q"}]
    assert len(client.asked) == 2


async def test_callers_of_the_same_query_share_one_flight() -> None:
    shared, client = SharedQueries(4), Client()
    client.open.clear()
    callers = [ask(shared, client, "q") for _ in range(5)]
    await settle()
    callers[0].cancel()  # the first caller gives up: the others still get their answer
    client.open.set()
    assert await asyncio.gather(*callers[1:]) == [[{"q": "q"}]] * 4
    assert client.asked == ["q"]


async def test_the_gate_lets_in_as_many_as_it_has_slots_in_order() -> None:
    shared, client = SharedQueries(2), Client()
    client.open.clear()
    callers = [ask(shared, client, f"q{n}") for n in range(6)]
    await settle()
    assert client.asked == ["q0", "q1"]
    # What does not go through the gate (a page) does not wait for it.
    page = ask(shared, client, "page", gated=False)
    await settle()
    assert client.asked == ["q0", "q1", "page"]
    client.most_running = 0
    client.open.set()
    await asyncio.gather(page, *callers)
    assert client.asked == ["q0", "q1", "page", "q2", "q3", "q4", "q5"]
    assert client.most_running <= 2


async def test_a_query_nobody_waits_for_gives_up_its_turn() -> None:
    shared, client = SharedQueries(1), Client()
    client.open.clear()
    first = ask(shared, client, "first")
    await settle()
    dropped = ask(shared, client, "dropped", gone)
    # One of two callers is still there: asked.
    half = [ask(shared, client, "half", gone), ask(shared, client, "half", here)]
    # A caller that gave up itself (its deadline) does not wait either.
    late = ask(shared, client, "late")
    await settle()
    late.cancel()
    client.open.set()
    await first
    with pytest.raises(NobodyWaitsError):
        await dropped
    assert await asyncio.gather(*half) == [[{"q": "half"}]] * 2
    await settle()
    assert client.asked == ["first", "half"]
    # Neither is remembered: the next caller is answered.
    assert await ask(shared, client, "dropped") == [{"q": "dropped"}]


async def test_a_caller_that_gives_up_does_not_free_the_slot_of_a_running_query() -> None:
    shared, client = SharedQueries(1), Client()
    client.open.clear()
    first = ask(shared, client, "first")
    await settle()
    first.cancel()
    second = ask(shared, client, "second")
    await settle()
    assert client.asked == ["first"]  # QLever still works on it
    client.open.set()
    assert await second == [{"q": "second"}]
    assert await ask(shared, client, "first") == [{"q": "first"}]
    assert client.asked == ["first", "second"]  # its answer was kept


async def test_closing_stops_what_is_running() -> None:
    shared, client = SharedQueries(1), Client()
    client.open.clear()
    waiting = ask(shared, client, "q")
    await settle()
    await shared.aclose()
    with pytest.raises(asyncio.CancelledError):
        await waiting
    assert client.running == 0
