"""The Resource Introspection Proxy (Phase 2 Step 2.12; spec §6.4).

``lae.introspect.service.introspect`` fetches a URL a user dropped or pasted through the SSRF
egress policy (``lae.net.egress``, ADR-0054) and ``lae.introspect.classify`` turns the answer
into a ``kind`` and Linked Art fragments; ``lae.introspect.html`` reads web pages without
executing anything. ``POST /api/introspect`` (``lae.api.introspect``) serves it.
"""
