"""Curation of records beyond editing one draft: delete (Step 2.5); merge and unmerge (Step 2.6).

- ``referrers``: which published records and Value Sets refer to a record (``find_referrers``).
- ``delete``: the delete transaction (``delete_record``), refused while the record is referred to.
- ``merge``: ``plan_merge``, ``execute_merge``, ``unmerge`` (Step 2.6); ``merge_document``, the
  merged document; ``merge_errors``, the ``LAE-MERGE-*`` codes; ``resolve``, references to merged
  records resolved to their merge end (also used by publish).
"""
