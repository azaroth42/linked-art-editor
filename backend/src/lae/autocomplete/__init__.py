"""The names tables autocomplete reads (issue #304, ADR-0073, contract 2.20c).

``fold`` (one folding function for writer and query), ``facts`` (what an entity can be found by,
and its rows), ``store`` (writing one entity, indexing the pending ones), ``build`` (filling and
rebuilding), ``audit`` (checking and repairing), ``jobs`` (the scheduler's two jobs) and ``cli``
(``lae autocomplete``). The queries are in ``lae.search.autocomplete``.

``lae.labels.upsert`` and the bulk loads write through this package, so it imports neither
``lae.search`` nor ``lae.labels.upsert``.
"""
