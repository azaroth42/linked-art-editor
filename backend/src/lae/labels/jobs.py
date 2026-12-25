"""The scheduler's job for stored labels (contract 1.19c §5.1): ``labels_refresh``, daily.

``lae relabel --if-stale``: after a concept here became, or ceased to be, a language or Primary
Name, the rows of records published before are recomputed within a day, once however many concepts
were edited; and after an upgrade whose relabel was forgotten. Any other day it only compares
``sync_state.labels``.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import time
from typing import Any, Final

from lae.labels.relabel import RelabelBusy, relabel
from lae.labels.state import check_labels
from lae.logging import get_logger
from lae.scheduler.jobs import JobContext

JOB_NAME: Final = "labels_refresh"
JOB_TIME: Final = time(3, 30)
"""UTC; before the audit of autocomplete (04:30)."""

_RESULT: Final = ("up_to_date", "rows", "changed_total", "skipped_locked", "stopped", "complete")

logger = get_logger(__name__)


async def refresh_job(ctx: JobContext) -> Mapping[str, Any]:
    """``labels_refresh``: relabel if the stored labels are stale.

    Not in the ``api`` process (Run Now on the Health page): the work takes minutes of CPU there.
    """
    language = ctx.settings.label_language
    if ctx.in_api:
        if await check_labels(ctx.engine, language) == "ok":
            return {"up_to_date": True}
        return {"skipped": "in_api", "stale": True, "run": "lae relabel"}
    try:
        summary = await relabel(
            ctx.settings.database_url, language, if_stale=True, stop=ctx.should_stop
        )
    except RelabelBusy as error:
        return {"skipped": str(error)}
    if not summary["complete"] and not summary["stopped"]:
        logger.error(
            "labels_refresh_incomplete",
            skipped_locked=summary["skipped_locked"],
            sidecars=summary["sidecars"],
        )
    return {key: summary[key] for key in _RESULT}
