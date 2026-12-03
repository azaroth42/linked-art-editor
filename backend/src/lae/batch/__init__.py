"""Batch edits of many records (Phase 2 Step 2.8).

- ``service``: ``stage_find_replace``, ``stage_fill_down``, ``commit``, ``revert``,
  ``get_batch``, ``select_records``. Read its module docstring first: it says how a batch reuses
  publish's check and merge's locks and writes.
- ``operation``: the change a batch makes to one record (a pure function).
- ``selection``: resolving a selector (a Set, a search, ids, ``uses``) to record ids.
- ``errors``: the ``LAE-BATCH-NNN`` codes.

The HTTP endpoints are in ``lae.api.batches``.
"""
