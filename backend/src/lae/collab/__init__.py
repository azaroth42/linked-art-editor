"""Collaboration: comment threads, watchlists, notifications, draft summaries (Phase 2 Step 2.9).

Modules (contract ``docs/contracts/2.9-collab-hooks.md``, ADR-0050):

- ``notify``: the notification events and ``emit``, which writes them in the caller's
  transaction. Light on purpose (models and SQL only): ``crdt-ws`` imports it for the
  first-edit hook, so nothing here may import the validation pipeline.
- ``threads``: comment threads and comments (create, list, comment, resolve; mentions).
- ``watch``: a user's watches (put, delete, list).
- ``summary``: the scheduler job that keeps the Review Inbox's validation summaries.

This package's ``__init__`` imports nothing, so ``from lae.collab import notify`` stays light.
"""
