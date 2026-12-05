"""Running an external command for a backup job: output into the job's log, a deadline, no orphans.

``run_command`` starts the program without a shell (``asyncio.create_subprocess_exec``, stdin
from ``/dev/null``), feeds every line it prints into the job's ``JobLog`` (redacted, bounded)
or, for a command whose output is data (``pgbackrest info --output=json``, ``repo-get``), hands
standard output to a sink and logs only standard error. When the deadline passes, or the job is
cancelled (``lae api`` or ``lae scheduler`` stopping), the program gets ``SIGTERM``, then
``SIGKILL`` after ``KILL_AFTER_SECONDS``; ``sudo`` passes ``SIGTERM`` on to the program it runs.
"""

from __future__ import annotations

import asyncio
import contextlib
import shlex
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Final

from lae.backup.log import JobLog

KILL_AFTER_SECONDS: Final = 10.0
READ_CHUNK: Final = 64 * 1024
MAX_PENDING_LINE: Final = 64 * 1024
"""Output without a newline for this long is logged as a line of its own."""


class CommandNotFoundError(Exception):
    """The program does not exist or cannot be executed."""


@dataclass(frozen=True, slots=True)
class CommandResult:
    """How a command ended: its exit status (``None`` when stopped at the deadline)."""

    returncode: int | None
    timed_out: bool = False

    @property
    def ok(self) -> bool:
        """Exited with status 0."""
        return self.returncode == 0 and not self.timed_out


def display(argv: Sequence[str]) -> str:
    """A command line as a shell would read it (for the log; secrets are redacted there)."""
    return shlex.join(argv)


async def _pump_lines(stream: asyncio.StreamReader, log: JobLog) -> None:
    pending = b""
    while chunk := await stream.read(READ_CHUNK):
        pending += chunk
        *complete, pending = pending.split(b"\n")
        for raw in complete:
            log.line(raw.decode("utf-8", "replace"))
        if len(pending) > MAX_PENDING_LINE:
            log.line(pending.decode("utf-8", "replace"))
            pending = b""
    if pending:
        log.line(pending.decode("utf-8", "replace"))


async def _pump_sink(stream: asyncio.StreamReader, sink: Callable[[bytes], None]) -> None:
    while chunk := await stream.read(READ_CHUNK):
        sink(chunk)


async def _stop(process: asyncio.subprocess.Process) -> None:
    """``SIGTERM``, then ``SIGKILL`` if it is still running ``KILL_AFTER_SECONDS`` later."""
    if process.returncode is not None:
        return
    with contextlib.suppress(ProcessLookupError):
        process.terminate()
    try:
        await asyncio.wait_for(process.wait(), KILL_AFTER_SECONDS)
    except TimeoutError:
        with contextlib.suppress(ProcessLookupError):
            process.kill()
        await process.wait()


async def run_command(
    argv: Sequence[str],
    *,
    log: JobLog,
    seconds: float,
    stdout_sink: Callable[[bytes], None] | None = None,
    log_command: bool = True,
) -> CommandResult:
    """Run ``argv`` to completion or ``seconds``; its output goes to ``log``.

    With ``stdout_sink``, standard output goes to the sink and standard error to the log.
    Raises ``CommandNotFoundError`` when the program cannot be started. Cancellation stops
    the program before it is re-raised.
    """
    if log_command:
        log.note(f"$ {display(argv)}")
    try:
        process = await asyncio.create_subprocess_exec(
            *argv,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE
            if stdout_sink is not None
            else asyncio.subprocess.STDOUT,
        )
    except (FileNotFoundError, PermissionError, NotADirectoryError) as error:
        raise CommandNotFoundError(f"{argv[0]}: {error.strerror or error}") from error
    assert process.stdout is not None
    pumps = []
    if stdout_sink is None:
        pumps.append(_pump_lines(process.stdout, log))
    else:
        assert process.stderr is not None
        pumps.append(_pump_sink(process.stdout, stdout_sink))
        pumps.append(_pump_lines(process.stderr, log))

    async def finish() -> int:
        await asyncio.gather(*pumps)
        return await process.wait()

    try:
        returncode = await asyncio.wait_for(finish(), seconds)
    except TimeoutError:
        await _stop(process)
        log.note(f"stopped after {seconds:.0f} s: {argv[0]}")
        return CommandResult(None, timed_out=True)
    finally:
        if process.returncode is None:
            # Cancelled (or the pumps failed): never leave the program running.
            await asyncio.shield(_stop(process))
    if returncode != 0:
        log.note(f"exit status {returncode}: {argv[0]}")
    return CommandResult(returncode)
