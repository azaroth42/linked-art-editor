"""Backups with pgBackRest: backup and verify runs, the scratch cluster (Phase 2 Step 2.19).

Modules:

- ``jobs``: one run, one ``backup_jobs`` row; the backup lock; the scheduler's
  ``backup_incremental``, ``backup_full`` and ``backup_verify`` jobs (ADR-0063).
- ``pgbackrest``: the pgBackRest commands (``backup``, ``info``, ``repo-get``, ``restore``).
- ``scratch``: the verify job's throwaway PostgreSQL cluster, always removed.
- ``process``: running a command with a deadline, its output into the job's log.
- ``log``: the job's log, redacted and bounded.
- ``runner``: on-demand runs of the ``api`` process (``POST /api/admin/backups``).
- ``cli``: ``lae backup run|verify|list``.

The pgBackRest configuration and PostgreSQL's WAL archiving are files in
``deploy/pgbackrest/`` that the operator installs (``deploy/README.md``, "Backups").
"""
