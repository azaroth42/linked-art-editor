"""``QLeverControl``: the real ``IndexControl`` of blue/green rebuilds (Step 2.18, scaffolding).

Subprocess calls of qlever-control with ``deploy/Qleverfile`` (``lae.bootstrap.index``):

- ``build``: ``run_qlever_index`` (``qlever index`` in a fresh directory; the output in
  ``qlever-index-command-output.txt``; a stop request terminates the subprocess it started,
  through its own process handle), at a lower CPU priority (``BUILD_NICE``). A failure is
  ``LAE-QLEVER-005`` with the last 20 lines.
- ``start``: ``start_qlever`` (``qlever start --persist-updates``, then ``/ping``); a failure is
  ``LAE-QLEVER-006`` (``check: start``).
- ``stop``: exactly ``stop_command(name, port)`` (``qlever stop --name <name> --cmdline-regex
  '^\\S*qlever-server -i <name> .*-p <port> '``). Never a bare ``qlever stop``, never by port
  alone (contract ``docs/contracts/2.18-qlever-blue-green.md`` §3.10 item 39).
- ``serving``: a process whose command line matches that same regex exists (``pgrep -f``) and
  ``/ping`` on the port answers 200.
- ``port_in_use``: something accepts TCP connections on ``localhost:<port>``.

``create`` refuses (``LAE-QLEVER-002``) without ``qlever`` and ``qlever-index`` on ``PATH`` or
without the rebuild settings.
"""

from __future__ import annotations

import re
import shutil
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any, Final

import httpx

from lae.bootstrap.index import (
    IndexBuildError,
    IndexStopped,
    port_in_use,
    run_qlever_index,
    start_qlever,
    stop_command,
)
from lae.logging import get_logger
from lae.net.internal import internal_sync_client
from lae.settings import Settings
from lae.sync.active import access_token
from lae.sync.rebuild import (
    BUILD_NICE,
    GREEN_NOT_READY,
    INDEX_FAILED,
    NOT_CONFIGURED,
    RebuildError,
    RebuildStoppedError,
    configuration_missing,
)

START_TIMEOUT_S: Final = 600.0
PING_TIMEOUT_S: Final = 2.0
STOP_TIMEOUT_S: Final = 60.0

logger = get_logger(__name__)


_ERE_SPECIAL: Final = re.compile(r"([.\[\]()*+?{}|^$\\])")


def server_regex(name: str, port: int) -> str:
    """The command line of exactly the server of index ``name`` on ``port``, as an extended
    regular expression for ``pgrep -f`` (``stop_command``'s, without Perl classes)."""
    escaped = _ERE_SPECIAL.sub(r"\\\1", name)
    return f"^[^ ]*qlever-server -i {escaped} .*-p {port} "


class QLeverControl:
    """``IndexControl`` through qlever-control and ``deploy/Qleverfile``."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.token = access_token(settings)
        self.calls: list[tuple[str, ...]] = []
        """Every command this object ran (``stop`` included), for the operator's log."""

    @classmethod
    def create(cls, settings: Settings) -> QLeverControl:
        """A control for ``settings``; ``LAE-QLEVER-002`` when rebuilds cannot run here."""
        missing = configuration_missing(settings)
        for command in ("qlever", "qlever-index", "qlever-server"):
            if shutil.which(command) is None:
                missing.append(f"{command} on PATH")
        if missing:
            raise RebuildError(NOT_CONFIGURED, missing=missing)
        return cls(settings)

    def build(
        self,
        export: Path,
        index_dir: Path,
        name: str,
        *,
        should_stop: Callable[[], bool] | None = None,
    ) -> dict[str, Any]:
        try:
            return run_qlever_index(
                export,
                index_dir,
                name,
                access_token=self.token,
                should_stop=should_stop or (lambda: False),
                nice=BUILD_NICE,
            )
        except IndexStopped as stopped:
            raise RebuildStoppedError(str(stopped)) from stopped
        except IndexBuildError as error:
            tail = str(error).partition("\n")[2] or str(error)
            raise RebuildError(INDEX_FAILED, tail=tail[-4000:]) from error

    def start(self, index_dir: Path, name: str, port: int) -> None:
        try:
            start_qlever(
                index_dir, name, port, access_token=self.token, ready_timeout_s=START_TIMEOUT_S
            )
        except IndexBuildError as error:
            raise RebuildError(GREEN_NOT_READY, check="start", detail=str(error)[-2000:]) from error

    def stop(self, name: str, port: int) -> None:
        command = stop_command(name, port)
        self.calls.append(tuple(command))
        logger.info("qlever_server_stop", name=name, port=port)
        result = subprocess.run(
            command, capture_output=True, check=False, timeout=STOP_TIMEOUT_S, cwd=self._cwd()
        )
        if result.returncode != 0:
            logger.warning(
                "qlever_server_stop_failed",
                name=name,
                port=port,
                output=(result.stdout + result.stderr).decode("utf-8", "replace")[-2000:],
            )

    def serving(self, name: str, port: int) -> bool:
        found = subprocess.run(
            ["pgrep", "-f", server_regex(name, port)], capture_output=True, check=False
        )
        if found.returncode != 0:
            return False
        try:
            with internal_sync_client(timeout=PING_TIMEOUT_S) as client:
                return client.get(f"http://localhost:{port}/ping").status_code == 200
        except httpx.HTTPError:
            return False

    def port_in_use(self, port: int) -> bool:
        return port_in_use(port)

    def _cwd(self) -> Path | None:
        directory = self.settings.qlever_data_dir
        return directory if directory is not None and directory.is_dir() else None
