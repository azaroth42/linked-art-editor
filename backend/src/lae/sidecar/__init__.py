"""Sidecar authority datasets: AAT, ULAN, TGN, the Wikidata subset and GeoNames (Phase 2 Step 2.14).

A sidecar is an authority dataset loaded beside the records, never edited here: its entities
are in QLever in their own graph (``urn:graph:sidecar:<id>:<version>``), their labels in
``entity_labels`` with ``source = <id>``, and ``sidecar_datasets`` says which version is live.
Autocomplete, Value Set membership and the gazetteer read them; nothing writes them except the
ingestion cascade (ADR-0057).

- ``lae.sidecar.datasets``: dataset ids, graph IRIs, versions, the on-disk layout, error codes.
- ``lae.sidecar.build``: one Linked Art record to its N-Quads and ``entity_labels`` row (pure,
  runs in worker processes).
- ``lae.sidecar.ingest``: ``ingest(dataset_id, source_path, version)``, the cascade.
- ``lae.sidecar.service``: listing and unloading, shared by the CLI and the admin API.
- ``lae.sidecar.sources``: adapters that turn Getty, a LUX Wikidata export and GeoNames dumps
  into the JSONL ``ingest`` reads.
- ``lae.sidecar.cli``: ``lae sidecar <load|unload|list|getty|getty-changes|wikidata|geonames>``.
"""
