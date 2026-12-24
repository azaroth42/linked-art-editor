"""HTTP API (FastAPI routers).

``routers()`` is the registry ``lae.app.create_app`` includes. A step that adds a router module
imports it inside ``routers()`` (lazily, so submodules may import from ``lae.api``) and appends
its ``router``.
"""

from __future__ import annotations

from fastapi import APIRouter


def routers() -> list[APIRouter]:
    """Return every HTTP API router, in registration order."""
    from lae.api import (
        activity,
        admin_ops,
        admin_qlever,
        backups,
        batches,
        collab,
        curation,
        drafts,
        entities,
        introspect,
        merge,
        profiles,
        public,
        publish,
        records,
        revisions,
        sidecars,
        sparql_public,
        templates,
        users,
        validation,
        vocab,
        vocab_admin,
    )
    from lae.auth import oidc, tokens
    from lae.search import autocomplete, facets, gazetteer

    return [
        oidc.router,
        tokens.router,
        # Before records.router: its /{record_id}/... routes must not see /from-template/{name}.
        templates.records_router,
        templates.router,
        records.router,
        revisions.router,
        public.router,
        activity.router,
        validation.router,
        autocomplete.router,
        gazetteer.router,
        facets.router,
        drafts.router,
        vocab.router,
        entities.router,
        vocab_admin.router,
        profiles.router,
        publish.router,
        curation.router,
        merge.records_router,
        merge.batches_router,
        users.router,
        batches.router,
        collab.threads_router,
        introspect.router,
        sidecars.router,
        admin_ops.router,
        admin_qlever.router,
        backups.router,
        sparql_public.router,
    ]
