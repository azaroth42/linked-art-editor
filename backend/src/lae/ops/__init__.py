"""Operations (Phase 2 Step 2.17): health, metrics, maintenance mode, the sync queue, daemons.

- ``maintenance``: the read-only maintenance gate in front of record writes (ADR-0056).
- ``health``: the readiness checks of ``GET /health/ready`` and the Health dashboard's data.
- ``metrics``: ``GET /metrics`` (Prometheus) of ``api`` and its request-duration middleware.
- ``outbox``: sync-queue counts, dead letters, Retry and Skip.
- ``daemons``: the scheduler's jobs with Run Now.
- ``errors``: the ``LAE-OPS-NNN`` codes.

The settings themselves are ``lae.settings_store``.
"""
