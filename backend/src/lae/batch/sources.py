"""Reading the input of a batch import under its limits (Step 2.15; contract 2.15 §2.2, §3.10).

An ``ImportSource`` is a name and one or more files, each opened as a byte stream: the upload of
``POST /api/batches/import``, or a path given to ``lae import`` (a file, or for ``jsonld`` a
directory read as ``lae.bootstrap.source`` reads one). Everything is read in chunks and counted
after gzip decompression; reading stops at ``Settings.import_max_bytes + 1`` bytes (413
``LAE-IMPORT-002``), so a small ``.gz`` that inflates past the limit is refused too. Nothing is
staged when any of these raise.

- **JSON-LD**: a ``*.json`` file is one item (``source`` = the file's name); a ``*.jsonl`` /
  ``*.ndjson`` file one item per non-blank line (``<name>:<line>``); any of them may end in
  ``.gz``. The items stay bytes here; ``lae.batch.importing`` parses each with ``orjson``.
- **CSV** (one ``*.csv`` file, optionally ``.gz``): UTF-8, a leading BOM dropped, comma, ``"``
  quoting, Python's ``csv`` without dialect sniffing. The header row must have unique, non-empty
  names, at most ``CSV_MAX_COLUMNS``. A data row whose field count differs from the header's, or
  with a field above ``CSV_MAX_FIELD_BYTES``, is returned with its problem: it becomes an
  ``invalid`` item (``LAE-IMPORT-010``), the other rows are read normally. Blank lines are not
  rows; ``row <n>`` numbers the data rows from 1.

**What PostgreSQL cannot give back** (``unstorable``). ``jsonb`` and ``text`` refuse the
character U+0000, and a number outside ``-2**63 … 2**64 - 1`` comes back from ``jsonb`` as an
integer that ``orjson`` (the canonical form of every record) cannot write. Such an item would
fail the staging insert, or stage and then fail every commit; so a JSON-LD item or a CSV row
with either is an ``invalid`` item (``LAE-IMPORT-010``, ``reason`` ``nul`` or ``number_range``),
and a file name or a CSV header with U+0000 refuses the file (``LAE-IMPORT-001``).

Raises ``LAE-IMPORT-001`` (``encoding``, ``gzip``, ``empty``, ``header``, ``columns``,
``suffix``) and ``LAE-IMPORT-002``.
"""

from __future__ import annotations

import csv
import gzip
import hashlib
import io
import sys
import zlib
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import IO, Any, Final, Literal, cast

from lae.batch import errors
from lae.bootstrap.source import input_files

ImportFormat = Literal["jsonld", "csv"]

READ_CHUNK: Final = 64 * 1024
"""Bytes read from a stream at a time."""

CSV_MAX_COLUMNS: Final = 256
"""Most columns of a CSV header."""

CSV_MAX_FIELD_BYTES: Final = 64 * 1024
"""Largest CSV field (UTF-8 bytes); a row with a larger one is ``invalid``."""

INSPECT_ROWS: Final = 5
"""Data rows ``POST /api/batches/import/inspect`` returns."""

JSONLD_SUFFIXES: Final = (".json", ".jsonl", ".ndjson")
CSV_SUFFIXES: Final = (".csv",)
JSONL_SUFFIXES: Final = (".jsonl", ".ndjson")
GZIP_SUFFIX: Final = ".gz"

NUL: Final = "\x00"
"""U+0000: PostgreSQL stores it in neither ``text`` nor ``jsonb``."""

NUMBER_MIN: Final = -(2**63)
NUMBER_MAX: Final = 2**64 - 1
"""The integers ``orjson`` writes. ``jsonb`` returns any number without a fraction as an
integer, so a float outside the range (``1e30``) comes back as one that cannot be written."""


def unstorable(value: Any) -> Literal["nul", "number_range"] | None:
    """Why ``value`` (parsed JSON) cannot be stored and read back; ``None`` when it can.

    ``nul``: a string or an object key contains U+0000. ``number_range``: a number is not finite
    or lies outside ``NUMBER_MIN … NUMBER_MAX``. Iterative, so depth never raises.
    """
    stack = [value]
    while stack:
        current = stack.pop()
        if isinstance(current, str):
            if NUL in current:
                return "nul"
        elif isinstance(current, bool) or current is None:
            continue
        elif isinstance(current, int | float):
            if current != current or not NUMBER_MIN <= current <= NUMBER_MAX:  # NaN, inf, range
                return "number_range"
        elif isinstance(current, dict):
            if any(isinstance(key, str) and NUL in key for key in current):
                return "nul"
            stack.extend(current.values())
        elif isinstance(current, list | tuple):
            stack.extend(current)
    return None


@dataclass(frozen=True, slots=True)
class SourceFile:
    """One input file: the name its items are reported under, and how to open it."""

    name: str
    open: Callable[[], IO[bytes]]


@dataclass(frozen=True, slots=True)
class ImportSource:
    """What a staging reads: a name (the upload's file name, or the CLI's path) and its files."""

    name: str
    files: tuple[SourceFile, ...]

    @classmethod
    def from_stream(cls, name: str, stream: IO[bytes]) -> ImportSource:
        """One uploaded file (the stream is read from its current position)."""
        return cls(name, (SourceFile(name, lambda: cast(IO[bytes], _Unclosed(stream))),))

    @classmethod
    def from_path(cls, path: Path, fmt: ImportFormat) -> ImportSource:
        """A file, or (``jsonld`` only) a directory of ``.json`` / JSON Lines files."""
        if fmt == "csv" or path.is_file():
            if not path.is_file():
                raise errors.import_unreadable("empty", f"no such file: {path.name}")
            return cls(path.name, (SourceFile(path.name, _opener(path)),))
        if not path.is_dir():
            raise errors.import_unreadable("empty", f"no such file or directory: {path.name}")
        files = tuple(
            SourceFile(file.relative_to(path).as_posix(), _opener(file))
            for file in input_files(path)
        )
        return cls(path.name, files)


def _opener(path: Path) -> Callable[[], IO[bytes]]:
    return lambda: path.open("rb")


class _Unclosed(io.RawIOBase):
    """A view of a stream that the caller keeps open (an upload's spooled file)."""

    def __init__(self, stream: IO[bytes]) -> None:
        self._stream = stream

    def readable(self) -> bool:
        return True

    def readinto(self, buffer: bytearray | memoryview) -> int:  # type: ignore[override]
        data = self._stream.read(len(buffer))
        buffer[: len(data)] = data
        return len(data)


@dataclass(slots=True)
class RawItem:
    """One input item before it is parsed: where it came from and its bytes (JSON-LD)."""

    source: str
    text: bytes


@dataclass(slots=True)
class CsvRow:
    """One CSV data row: its cells, or why it is not a row of the header's shape."""

    source: str
    cells: list[str]
    problem: str | None = None
    """``field_count``, ``field_too_large`` or ``nul`` (``LAE-IMPORT-010``); ``None`` when
    usable."""


@dataclass(slots=True)
class ReadInput:
    """What was read: the items and the input's identity (``ImportSummary``)."""

    sha256: str
    total_bytes: int
    items: list[RawItem] = field(default_factory=list)
    headers: list[str] = field(default_factory=list)
    rows: list[CsvRow] = field(default_factory=list)


def _suffix(name: str) -> str:
    lowered = name.lower()
    return lowered.removesuffix(GZIP_SUFFIX)


def _check_suffix(name: str, fmt: ImportFormat) -> None:
    allowed = CSV_SUFFIXES if fmt == "csv" else JSONLD_SUFFIXES
    if NUL in name:  # the name is stored (``source``, the manifest)
        raise errors.import_unreadable("suffix", name.replace(NUL, "\\0"))
    if not _suffix(name).endswith(allowed):
        raise errors.import_unreadable("suffix", name)


class _Counter:
    """Counts the bytes read across every file of one source, and hashes them."""

    def __init__(self, max_bytes: int) -> None:
        self.max_bytes = max_bytes
        self.total = 0
        self.digest = hashlib.sha256()

    def read_all(self, file: SourceFile) -> bytes:
        """Read ``file`` whole, decompressed if its name ends in ``.gz``, under the limit."""
        parts: list[bytes] = []
        with file.open() as raw:
            stream: IO[bytes] = raw
            if file.name.lower().endswith(GZIP_SUFFIX):
                stream = gzip.GzipFile(fileobj=raw, mode="rb")  # type: ignore[assignment]
            try:
                while True:
                    # Never more than one byte past the limit: a bomb is not inflated further.
                    wanted = min(READ_CHUNK, self.max_bytes + 1 - self.total)
                    chunk = stream.read(wanted)
                    if not chunk:
                        break
                    self.total += len(chunk)
                    if self.total > self.max_bytes:
                        raise errors.import_too_large(self.max_bytes)
                    self.digest.update(chunk)
                    parts.append(chunk)
            except (OSError, EOFError, zlib.error) as error:  # gzip.BadGzipFile is an OSError
                raise errors.import_unreadable("gzip", f"{file.name}: {error}") from None
        return b"".join(parts)


def _decode(name: str, data: bytes) -> str:
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError as error:
        raise errors.import_unreadable("encoding", f"{name}: byte {error.start}") from None


def read_jsonld(source: ImportSource, max_bytes: int) -> ReadInput:
    """Every JSON-LD item of ``source``, in file and line order (module docstring)."""
    counter = _Counter(max_bytes)
    items: list[RawItem] = []
    for file in source.files:
        _check_suffix(file.name, "jsonld")
        data = counter.read_all(file)
        _decode(file.name, data)  # the whole file must be UTF-8
        if _suffix(file.name).endswith(JSONL_SUFFIXES):
            for number, line in enumerate(data.split(b"\n"), start=1):
                stripped = line.strip()
                if stripped:
                    items.append(RawItem(f"{file.name}:{number}", stripped))
        elif data.strip():
            items.append(RawItem(file.name, data.strip()))
    if not items:
        raise errors.import_unreadable("empty", source.name)
    return ReadInput(counter.digest.hexdigest(), counter.total, items=items)


def _allow_large_fields(max_bytes: int) -> None:
    """Let ``csv`` read fields up to the input's size; their size is checked per field here.

    ``csv.field_size_limit`` is process-wide; raising it only lets this module see a long field
    and report it on its row (``field_too_large``) instead of failing the whole file.
    """
    wanted = min(max(max_bytes + 1, CSV_MAX_FIELD_BYTES + 1), sys.maxsize)
    if csv.field_size_limit() < wanted:
        csv.field_size_limit(wanted)


def _csv_rows(name: str, text: str) -> tuple[list[str], list[list[str]]]:
    reader = csv.reader(io.StringIO(text, newline=""), dialect="excel", strict=False)
    try:
        rows = [row for row in reader if row]
    except csv.Error as error:
        raise errors.import_unreadable("columns", f"{name}: {error}") from None
    if not rows:
        raise errors.import_unreadable("empty", name)
    return rows[0], rows[1:]


def _check_header(headers: Sequence[str]) -> None:
    if len(headers) > CSV_MAX_COLUMNS:
        raise errors.import_unreadable("columns", f"{len(headers)} columns")
    seen: set[str] = set()
    for header in headers:
        if not header.strip() or header in seen or NUL in header:
            raise errors.import_unreadable("header", header.replace(NUL, "\\0"))
        seen.add(header)


def read_csv(source: ImportSource, max_bytes: int, *, limit_rows: int | None = None) -> ReadInput:
    """The header and every data row of a one-file CSV source (module docstring)."""
    if len(source.files) != 1:
        raise errors.import_unreadable("suffix", source.name)
    (file,) = source.files
    _check_suffix(file.name, "csv")
    counter = _Counter(max_bytes)
    text = _decode(file.name, counter.read_all(file))
    _allow_large_fields(max_bytes)
    headers, data_rows = _csv_rows(file.name, text)
    _check_header(headers)
    rows: list[CsvRow] = []
    for number, cells in enumerate(data_rows, start=1):
        if limit_rows is not None and number > limit_rows:
            break
        row = CsvRow(f"row {number}", cells)
        if len(cells) != len(headers):
            row.problem = "field_count"
        elif any(len(cell.encode("utf-8")) > CSV_MAX_FIELD_BYTES for cell in cells):
            row.problem = "field_too_large"
        elif any(NUL in cell for cell in cells):
            row.problem = "nul"
        rows.append(row)
    return ReadInput(counter.digest.hexdigest(), counter.total, headers=headers, rows=rows)


def inspect_csv(source: ImportSource, max_bytes: int) -> tuple[list[str], list[list[str]]]:
    """The header and the first ``INSPECT_ROWS`` data rows (nothing is stored)."""
    found = read_csv(source, max_bytes, limit_rows=INSPECT_ROWS)
    return found.headers, [row.cells for row in found.rows]
