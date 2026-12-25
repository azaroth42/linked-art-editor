"""``/ws/system``: the read-only broadcast channel of ``crdt-ws`` (Phase 2 Step 2.17).

Every signed-in editor's browser keeps one socket to ``/ws/system`` (``frontend/src/app/
useSystemChannel.ts``). The server sends JSON text frames ``{"type": ..., "payload": {...}}``
and reads nothing: any frame a client sends is ignored. Today there is one type:

- ``maintenance``: ``{"maintenance_mode": bool, "maintenance_banner": {<tag>: <text>}}``. Sent
  to a socket when it joins (the current settings) and to every socket whenever ``api``
  broadcasts it after an administrator changed either setting. The editor shows the banner as
  a notice (a toast) and, while ``maintenance_mode`` is true, says that editing is paused.

**Handshake** (``serve_system``): the same ``Origin`` check as a room (a foreign origin gets HTTP
403 before the handshake is accepted), then the same authentication (token, dev user or session
cookie); without a user the socket is closed with ``4401 unauthenticated``. Any signed-in user
may listen.

**Broadcast** (``POST /internal/system/broadcast``, internal token): ``api`` sends
``{type, payload}``; ``crdt-ws`` drops its settings snapshot (so the room gate sees a
maintenance change at once), ends the pause of sockets whose updates maintenance dropped when
the message says it is over, and sends the message to every ``/ws/system`` socket. A socket
whose send fails is dropped. The answer is ``{delivered: n}``.
"""

from __future__ import annotations

import asyncio
import contextlib
from typing import Any, Final

from fastapi import WebSocket
from pydantic import BaseModel, Field

from lae.logging import get_logger
from lae.settings_store import SettingsStore

CLOSE_GOING_AWAY: Final = 1001
SEND_TIMEOUT_SECONDS: Final = 5.0
"""A socket that does not take a message within this time is dropped."""

logger = get_logger(__name__)


class SystemMessage(BaseModel):
    """Body of ``POST /internal/system/broadcast`` and every frame of ``/ws/system``."""

    type: str = Field(min_length=1, max_length=64)
    payload: dict[str, Any] = {}


class Delivered(BaseModel):
    """Answer of ``POST /internal/system/broadcast``."""

    delivered: int


MAINTENANCE_TYPE: Final = "maintenance"


async def maintenance_message(store: SettingsStore, *, fresh: bool = False) -> SystemMessage:
    """The ``maintenance`` message with the current settings."""
    values = await store.values(fresh=fresh)
    return SystemMessage(
        type=MAINTENANCE_TYPE,
        payload={
            "maintenance_mode": values["maintenance_mode"].value,
            "maintenance_banner": values["maintenance_banner"].value,
        },
    )


class SystemChannel:
    """The ``/ws/system`` sockets of this process."""

    def __init__(self) -> None:
        self._sockets: set[WebSocket] = set()

    def __len__(self) -> int:
        return len(self._sockets)

    def add(self, websocket: WebSocket) -> None:
        """Register an accepted, authenticated socket."""
        self._sockets.add(websocket)

    def discard(self, websocket: WebSocket) -> None:
        """Forget a socket (it closed)."""
        self._sockets.discard(websocket)

    async def send(self, websocket: WebSocket, message: SystemMessage) -> bool:
        """Send one message to one socket; ``False`` (and the socket forgotten) if it failed."""
        try:
            async with asyncio.timeout(SEND_TIMEOUT_SECONDS):
                await websocket.send_text(message.model_dump_json())
        except Exception:
            self.discard(websocket)
            return False
        return True

    async def broadcast(self, message: SystemMessage) -> int:
        """Send ``message`` to every socket; return how many took it."""
        sockets = list(self._sockets)
        results = await asyncio.gather(*(self.send(socket, message) for socket in sockets))
        delivered = sum(results)
        logger.info("system_broadcast", type=message.type, delivered=delivered)
        return delivered

    async def close_all(self) -> None:
        """Close every socket (the process stops); clients reconnect. A socket that does not take
        the close frame within ``SEND_TIMEOUT_SECONDS`` is left to the server."""

        async def close(socket: WebSocket) -> None:
            with contextlib.suppress(Exception):
                async with asyncio.timeout(SEND_TIMEOUT_SECONDS):
                    await socket.close(code=CLOSE_GOING_AWAY)

        await asyncio.gather(*(close(socket) for socket in self._sockets))
        self._sockets.clear()
