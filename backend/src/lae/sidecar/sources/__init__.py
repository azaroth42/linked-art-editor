"""Source adapters: each turns one authority's data into the JSONL ``lae.sidecar.ingest`` reads.

- ``getty``: AAT, ULAN, TGN records from ``data.getty.edu`` (already Linked Art), cached on disk,
  and the changes in Getty's ActivityStreams feed.
- ``wikidata``: the Wikidata records of an existing LUX LMDB export (no dump streaming).
- ``geonames``: ``allCountries.txt`` (or one country's file) with ``alternateNamesV2.txt`` for
  names by BCP 47 language.

Each writes one Linked Art record per line; ``lae sidecar load <id> <file> --version`` loads it.
"""
