"""Outbound HTTP (conventions §9, ADR-0054).

Every ``httpx`` client of ``lae`` is built here, so that the one place that decides where the
backend may connect is easy to audit; ``tests/net/test_no_raw_clients.py`` fails on a client
constructed anywhere else.

- ``lae.net.egress``: ``EgressPolicy``, the SSRF filter for every URL a user supplies (the
  Resource Introspection Proxy, later the link-rot checker and webhooks). It resolves DNS once,
  checks every address, connects to the checked address, re-checks every redirect hop and caps
  the time and the bytes read.
- ``lae.net.internal``: clients for the services the operator configures (QLever, ``crdt-ws``).
  They are never given a URL from a request.
"""
