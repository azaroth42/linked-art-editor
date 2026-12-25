"""``/api/admin/sidecars``: the Sidecar Dataset Manager's endpoints (Phase 2 Step 2.14).

All need ``manage_system`` (the System Admin role):

- ``GET /api/admin/sidecars``: every sidecar dataset (``aat``, ``ulan``, ``tgn``, ``wikidata``,
  ``geonames``) with its version, entity count, load time, status and manifest.
- ``POST /api/admin/sidecars/{id}/load`` (multipart form): ``version``, and either ``file`` (an
  uploaded ``.jsonl`` or ``.jsonl.gz``, saved under ``<sidecar_dir>/<id>/uploads/``) or ``path``
  (a file already on the server, inside ``LAE_SIDECAR_DIR``); ``prune`` deletes the dataset's
  rows the new version lacks. The load is admitted at once (lock taken, ``status = loading``)
  and answered ``202`` with the row; the cascade (``lae.sidecar.ingest.run_load``) runs after the
  response, and the page polls ``GET`` for the outcome.
- ``POST /api/admin/sidecars/{id}/unload``: ``lae.sidecar.service.unload``; ``200`` with the row.

Errors are the ``LAE-SIDECAR`` codes of ``lae.sidecar.datasets``: 404 ``001`` (unknown id), 422
``002`` (version), ``003`` (unreadable or outside ``LAE_SIDECAR_DIR``), ``008`` (neither or both of
``file`` and ``path``), 409 ``004`` (a load or unload is running), ``005`` (that version is live),
``015`` (a QLever rebuild is before its swap, Step 2.18), 503 ``006`` (QLever failed). Graph
updates go to the active index (``sync_state.qlever_active``), read under the dataset lock. A
load that fails after it was admitted (``007``, ``006``, any other) is reported in the row:
``status`` back to ``active`` (or ``failed``) and ``manifest.last_failure``.
"""

from __future__ import annotations

import asyncio
import uuid
from pathlib import Path as FilePath
from typing import IO, Annotated, Any, Final

import httpx
from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, Path, UploadFile, status
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, AsyncSession

from lae.api.errors import ApiError
from lae.app import get_app_settings, get_http_client
from lae.auth import CurrentUser, require
from lae.db.session import get_session, release_connection
from lae.logging import bind_log_context, get_logger
from lae.settings import Settings
from lae.sidecar.datasets import (
    DATASET_BUSY,
    INVALID_VERSION,
    NO_RECORDS,
    QLEVER_FAILED,
    REBUILD_RUNNING,
    SIDECAR_CODES,
    SOURCE_REQUIRED,
    SOURCE_UNREADABLE,
    UNKNOWN_DATASET,
    VERSION_ACTIVE,
    SidecarError,
    check_dataset,
    check_version,
    dataset_dir,
    inside_root,
)
from lae.sidecar.ingest import LoadPlan, begin_load, load_engine, run_load
from lae.sidecar.service import SidecarDatasetView, get_dataset, list_datasets, unload
from lae.sync.qlever_client import QLeverClient

UPLOAD_CHUNK: Final = 1024 * 1024

STATUS_OF: Final[dict[str, int]] = {
    UNKNOWN_DATASET: status.HTTP_404_NOT_FOUND,
    INVALID_VERSION: status.HTTP_422_UNPROCESSABLE_CONTENT,
    SOURCE_UNREADABLE: status.HTTP_422_UNPROCESSABLE_CONTENT,
    SOURCE_REQUIRED: status.HTTP_422_UNPROCESSABLE_CONTENT,
    NO_RECORDS: status.HTTP_422_UNPROCESSABLE_CONTENT,
    DATASET_BUSY: status.HTTP_409_CONFLICT,
    VERSION_ACTIVE: status.HTTP_409_CONFLICT,
    REBUILD_RUNNING: status.HTTP_409_CONFLICT,
    QLEVER_FAILED: status.HTTP_503_SERVICE_UNAVAILABLE,
}
assert set(STATUS_OF) == set(SIDECAR_CODES)

logger = get_logger(__name__)

router = APIRouter(prefix="/api/admin/sidecars", tags=["sidecars"])

SystemAdmin = Annotated[CurrentUser, Depends(require("manage_system"))]
Session = Annotated[AsyncSession, Depends(get_session)]
AppSettings = Annotated[Settings, Depends(get_app_settings)]
DatasetId = Annotated[str, Path(description="aat, ulan, tgn, wikidata or geonames")]

_RESPONSES: Final[dict[int | str, dict[str, Any]]] = {
    status.HTTP_404_NOT_FOUND: {"description": "LAE-SIDECAR-001"},
    status.HTTP_409_CONFLICT: {"description": "LAE-SIDECAR-004, LAE-SIDECAR-005, LAE-SIDECAR-015"},
    status.HTTP_422_UNPROCESSABLE_CONTENT: {
        "description": "LAE-SIDECAR-002, LAE-SIDECAR-003, LAE-SIDECAR-008"
    },
    status.HTTP_503_SERVICE_UNAVAILABLE: {"description": "LAE-SIDECAR-006"},
}


def api_error(error: SidecarError) -> ApiError:
    """The HTTP answer for a ``SidecarError``."""
    return ApiError(
        STATUS_OF.get(error.code, status.HTTP_422_UNPROCESSABLE_CONTENT), error.code, error.params
    )


def _known(dataset_id: str) -> str:
    try:
        return check_dataset(dataset_id)
    except SidecarError as error:
        raise api_error(error) from error


@router.get("")
async def get_sidecars(user: SystemAdmin, session: Session) -> list[SidecarDatasetView]:
    """Every sidecar dataset, loaded or not."""
    bind_log_context(user_id=user.id)
    return await list_datasets(session)


def _write_chunk(handle: IO[bytes], chunk: bytes) -> None:
    handle.write(chunk)


async def _save_upload(
    settings: Settings, dataset_id: str, version: str, upload: UploadFile
) -> FilePath:
    name = upload.filename or ""
    suffix = ".jsonl.gz" if name.endswith(".gz") else ".jsonl"
    target = (
        dataset_dir(settings, dataset_id) / "uploads" / f"{version}-{uuid.uuid4().hex[:8]}{suffix}"
    )
    await asyncio.to_thread(target.parent.mkdir, parents=True, exist_ok=True)
    handle = await asyncio.to_thread(target.open, "wb")
    try:
        while chunk := await upload.read(UPLOAD_CHUNK):
            await asyncio.to_thread(_write_chunk, handle, chunk)
    finally:
        await asyncio.to_thread(handle.close)
    return target


async def _finish_load(
    engine: AsyncEngine,
    conn: AsyncConnection,
    plan: LoadPlan,
    settings: Settings,
    qlever: QLeverClient | None,
    actor_id: uuid.UUID,
) -> None:
    """The cascade after the response; its outcome is in the dataset row (module docstring)."""
    try:
        await run_load(conn, plan, settings=settings, qlever=qlever, actor_id=actor_id)
    except Exception as error:  # noqa: BLE001 - recorded in the row by run_load; nobody awaits
        logger.warning("sidecar_admin_load_failed", dataset_id=plan.dataset_id, error=str(error))
    finally:
        await conn.close()
        await engine.dispose()
        if qlever is not None:
            await qlever.aclose()


@router.post("/{dataset_id}/load", status_code=status.HTTP_202_ACCEPTED, responses=_RESPONSES)
async def load_sidecar(
    dataset_id: DatasetId,
    user: SystemAdmin,
    session: Session,
    settings: AppSettings,
    http_client: Annotated[httpx.AsyncClient, Depends(get_http_client)],
    background: BackgroundTasks,
    version: Annotated[str, Form(description="Version name, e.g. 2026-12")],
    file: Annotated[UploadFile | None, File(description="JSONL or .jsonl.gz to load")] = None,
    path: Annotated[
        str | None, Form(description="A file on the server, inside LAE_SIDECAR_DIR")
    ] = None,
    prune: Annotated[bool, Form(description="Delete rows the new version lacks")] = False,
) -> SidecarDatasetView:
    """Admit a load of ``version`` and run it after answering (see the module docstring)."""
    bind_log_context(user_id=user.id)
    _known(dataset_id)
    try:
        check_version(version)
        if (file is None) == (path is None or not path.strip()):
            raise SidecarError(SOURCE_REQUIRED, {})
        if file is not None:
            source = await _save_upload(settings, dataset_id, version, file)
        else:
            assert path is not None
            source = await asyncio.to_thread(inside_root, settings, FilePath(path.strip()))
    except SidecarError as error:
        raise api_error(error) from error
    engine = load_engine(settings)
    conn = await engine.connect()
    try:
        plan = await begin_load(
            conn,
            dataset_id,
            source,
            version,
            prune=prune,
            settings=settings,
            http_client=http_client,
        )
    except BaseException as error:
        await conn.close()
        await engine.dispose()
        if file is not None:
            await asyncio.to_thread(source.unlink, missing_ok=True)
        if isinstance(error, SidecarError):
            raise api_error(error) from error
        raise
    background.add_task(
        _finish_load,
        engine,
        conn,
        plan,
        settings,
        plan.qlever,
        user.id,
    )
    answer = await get_dataset(session, dataset_id)
    # The request's session is closed only after the background task: without this the load would
    # hold a connection of the pool to its end (its own connection is not of the pool).
    await release_connection(session)
    return answer


@router.post("/{dataset_id}/unload", responses=_RESPONSES)
async def unload_sidecar(
    dataset_id: DatasetId,
    user: SystemAdmin,
    session: Session,
    settings: AppSettings,
    http_client: Annotated[httpx.AsyncClient, Depends(get_http_client)],
) -> SidecarDatasetView:
    """Remove the dataset's labels and graph."""
    bind_log_context(user_id=user.id)
    await release_connection(session)  # it authenticated the caller; the unload has its own
    _known(dataset_id)
    engine = load_engine(settings)
    try:
        async with engine.connect() as conn:
            return await unload(
                conn,
                dataset_id,
                settings=settings,
                active_index=True,
                http_client=http_client,
                actor_id=user.id,
            )
    except SidecarError as error:
        raise api_error(error) from error
    finally:
        await engine.dispose()
