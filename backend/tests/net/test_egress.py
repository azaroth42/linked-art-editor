"""The SSRF egress policy (Step 2.12, ADR-0054): every item of the hardening list.

No test reaches the internet. DNS is a fake resolver; connections go to a recording network
backend that answers with canned HTTP/1.1 bytes, or (``test_real_socket_*``) to a stub server
on loopback, which only a policy with a test ``ip_check`` may reach.
"""

from __future__ import annotations

import asyncio
import gzip
import ipaddress
from collections.abc import Callable, Iterable, Iterator, Sequence
from typing import Any

import httpcore
import pytest

from lae.net import egress
from lae.net.egress import (
    ADDRESS_BLOCKED,
    FETCH_FAILED,
    HOST_DENIED,
    HOST_NOT_ALLOWED,
    HOST_UNRESOLVED,
    INVALID_URL,
    MAX_BYTES,
    SCHEME_NOT_ALLOWED,
    TIMED_OUT,
    TOO_LARGE,
    TOO_MANY_REDIRECTS,
    UNSUPPORTED_ENCODING,
    USERINFO_NOT_ALLOWED,
    EgressError,
    EgressPolicy,
    IPAddress,
    PinnedBackend,
    PinnedTransport,
    blocked_reason,
    ipv4_literal,
    parse_rules,
)
from lae.settings import Settings

PUBLIC = "93.184.216.34"
PUBLIC_2 = "151.101.1.1"

DNS: dict[str, list[str]] = {
    "public.test": [PUBLIC],
    "other.test": [PUBLIC_2],
    "localhost": ["127.0.0.1"],
    "internal.test": ["10.0.0.5"],
    "metadata.test": ["169.254.169.254"],
    "mixed.test": [PUBLIC, "192.168.1.10"],
    "v6private.test": ["fd12::1"],
    "mapped.test": ["::ffff:127.0.0.1"],
    "sub.example.org": [PUBLIC],
    "example.org": [PUBLIC],
    "evil.example.org": [PUBLIC],
    "xn--bcher-kva.example": [PUBLIC],
}


class FakeResolver:
    """A resolver over ``DNS``; ``answers`` replaces it per call (DNS rebinding)."""

    def __init__(self, answers: dict[str, list[list[str]]] | None = None) -> None:
        self.answers = answers or {}
        self.calls: list[str] = []

    async def __call__(self, host: str, port: int) -> list[IPAddress]:
        self.calls.append(host)
        if host in self.answers and self.answers[host]:
            return [ipaddress.ip_address(a) for a in self.answers[host].pop(0)]
        if host not in DNS:
            raise OSError("no such host")
        return [ipaddress.ip_address(a) for a in DNS[host]]


def policy(**kwargs: Any) -> EgressPolicy:
    allow = kwargs.pop("allow", ())
    deny = kwargs.pop("deny", ())
    kwargs.setdefault("resolver", FakeResolver())
    return EgressPolicy(allow=parse_rules(allow), deny=parse_rules(deny), **kwargs)


# ------------------------------------------------------------------------------------------
# Addresses
# ------------------------------------------------------------------------------------------

BLOCKED = [
    # RFC 1918
    "10.0.0.1",
    "10.255.255.255",
    "172.16.0.1",
    "172.31.255.254",
    "192.168.0.1",
    # loopback, "this network"
    "127.0.0.1",
    "127.255.255.254",
    "0.0.0.0",
    "0.1.2.3",
    # link-local and the cloud metadata address
    "169.254.0.1",
    "169.254.169.254",
    # CGNAT
    "100.64.0.1",
    "100.127.255.254",
    # multicast, reserved, broadcast
    "224.0.0.1",
    "239.255.255.250",
    "240.0.0.1",
    "255.255.255.255",
    # documentation, benchmarking, IETF
    "192.0.2.1",
    "198.51.100.7",
    "203.0.113.9",
    "198.18.0.1",
    "192.0.0.8",
    # IPv6
    "::",
    "::1",
    "fc00::1",
    "fd12:3456::1",
    "fe80::1",
    "fec0::1",
    "ff02::1",
    "2001:db8::1",
    "100::1",
    "64:ff9b:1::1",
    # Teredo, IPv4-compatible
    "2001:0:4136:e378:8000:63bf:3fff:fdd2",
    "::127.0.0.1",
    "::8.8.8.8",
    # IPv4-mapped, NAT64, 6to4 forms of blocked IPv4 addresses
    "::ffff:127.0.0.1",
    "::ffff:10.0.0.1",
    "::ffff:169.254.169.254",
    "::ffff:7f00:1",
    "64:ff9b::7f00:1",
    "64:ff9b::a9fe:a9fe",
    "64:ff9b::10.1.2.3",
    "2002:7f00:1::",
    "2002:a9fe:a9fe::1",
]

ALLOWED = [
    "8.8.8.8",
    PUBLIC,
    "1.1.1.1",
    "2606:4700:4700::1111",
    "2a00:1450:4001:80b::200e",
    "::ffff:8.8.8.8",
    "64:ff9b::808:808",
    "2002:808:808::1",
]


@pytest.mark.parametrize("address", BLOCKED)
def test_blocked_addresses(address: str) -> None:
    assert blocked_reason(ipaddress.ip_address(address)) is not None


@pytest.mark.parametrize("address", ALLOWED)
def test_public_addresses(address: str) -> None:
    assert blocked_reason(ipaddress.ip_address(address)) is None


@pytest.mark.parametrize(
    ("host", "address"),
    [
        ("2130706433", "127.0.0.1"),
        ("0177.0.0.1", "127.0.0.1"),
        ("0x7f.0.0.1", "127.0.0.1"),
        ("0x7f.1", "127.0.0.1"),
        ("127.1", "127.0.0.1"),
        ("127.0.1", "127.0.0.1"),
        ("0x7f000001", "127.0.0.1"),
        ("017700000001", "127.0.0.1"),
        ("0", "0.0.0.0"),
        ("0xa9.0xfe.0xa9.0xfe", "169.254.169.254"),
        ("2852039166", "169.254.169.254"),
        ("10.1", "10.0.0.1"),
        ("8.8.8.8", "8.8.8.8"),
        ("8.8.8.8.", "8.8.8.8"),
        ("134744072", "8.8.8.8"),
    ],
)
def test_ipv4_literals_in_odd_encodings(host: str, address: str) -> None:
    assert ipv4_literal(host) == ipaddress.IPv4Address(address)


@pytest.mark.parametrize("host", ["example.org", "a1.example", "1.example.org", "xn--80ak6aa92e"])
def test_host_names_are_not_literals(host: str) -> None:
    assert ipv4_literal(host) is None


@pytest.mark.parametrize("host", ["1.2.3.4.5", "256.1.1.1", "09.1.1.1", "1.2.3.4294967296", "a.1"])
def test_malformed_ipv4_literals(host: str) -> None:
    with pytest.raises(EgressError) as raised:
        ipv4_literal(host)
    assert raised.value.code == INVALID_URL


# ------------------------------------------------------------------------------------------
# check()
# ------------------------------------------------------------------------------------------


async def refused(url: str, code: str, **kwargs: Any) -> EgressError:
    with pytest.raises(EgressError) as raised:
        await policy(**kwargs).check(url)
    assert raised.value.code == code, raised.value.params
    return raised.value


@pytest.mark.parametrize(
    "url",
    [
        "file:///etc/passwd",
        "ftp://public.test/",
        "gopher://public.test:70/_",
        "javascript:alert(1)",
        "data:text/plain,hi",
        "dict://public.test:11211/",
        "ws://public.test/",
    ],
)
async def test_only_http_and_https(url: str) -> None:
    await refused(url, SCHEME_NOT_ALLOWED)


@pytest.mark.parametrize(
    "url",
    ["http://user:pass@public.test/", "http://user@public.test/", "https://:x@public.test/"],
)
async def test_userinfo_is_refused(url: str) -> None:
    await refused(url, USERINFO_NOT_ALLOWED)


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1/",
        "http://2130706433/",
        "http://0x7f.1/",
        "http://127.1/",
        "http://0/",
        "http://169.254.169.254/latest/meta-data/",
        "http://0xa9fea9fe/",
        "http://10.0.0.1:8080/",
        "http://[::1]/",
        "http://[::ffff:127.0.0.1]/",
        "http://[::ffff:7f00:1]/",
        "http://[64:ff9b::a9fe:a9fe]/",
        "http://[fd00::1]/",
        "http://[fe80::1]/",
        "http://localhost/",
        "http://localhost./",
        "http://internal.test/",
        "http://metadata.test/",
        "http://mixed.test/",
        "http://v6private.test/",
        "http://mapped.test/",
    ],
)
async def test_blocked_hosts(url: str) -> None:
    error = await refused(url, ADDRESS_BLOCKED)
    assert "address" not in error.params  # the resolved address is never reported


async def test_dotted_octal_is_refused() -> None:
    # httpx itself refuses a dotted quad with leading zeros; either way nothing is fetched.
    with pytest.raises(EgressError) as raised:
        await policy().check("http://0177.0.0.1/")
    assert raised.value.code in (INVALID_URL, ADDRESS_BLOCKED)


@pytest.mark.parametrize(
    "url", ["http://1.2.3.4.5/", "http://256.0.0.1/", "http:///nohost", "http://" + "a" * 3000]
)
async def test_invalid_urls(url: str) -> None:
    await refused(url, INVALID_URL)


async def test_zone_ids_are_refused() -> None:
    with pytest.raises(EgressError) as raised:
        await policy().check("http://[fe80::1%25en0]/")
    assert raised.value.code in (INVALID_URL, ADDRESS_BLOCKED)


async def test_unresolvable_host() -> None:
    await refused("http://nowhere.test/", HOST_UNRESOLVED)


async def test_public_host_is_pinned_to_its_address() -> None:
    checked = await policy().check("https://public.test/a?b=c")
    assert checked.host == "public.test"
    assert checked.port == 443
    assert checked.address == ipaddress.ip_address(PUBLIC)


async def test_idn_host_is_checked_in_its_ascii_form() -> None:
    checked = await policy().check("http://bücher.example/")
    assert checked.host == "xn--bcher-kva.example"


async def test_deny_list_covers_subdomains() -> None:
    await refused("http://example.org/", HOST_DENIED, deny=["example.org"])
    await refused("http://sub.example.org/", HOST_DENIED, deny=["*.example.org"])
    await refused("http://evil.example.org/", HOST_DENIED, deny=[".example.org"])


async def test_deny_list_networks() -> None:
    await refused("http://public.test/", HOST_DENIED, deny=["93.184.216.0/24"])
    await refused(f"http://{PUBLIC}/", HOST_DENIED, deny=[PUBLIC])


async def test_allow_list() -> None:
    await refused("http://other.test/", HOST_NOT_ALLOWED, allow=["example.org"])
    assert (await policy(allow=["example.org"]).check("http://sub.example.org/")).host
    assert (await policy(allow=["93.184.216.0/24"]).check("http://public.test/")).host


async def test_deny_list_before_allow_list() -> None:
    await refused(
        "http://evil.example.org/", HOST_DENIED, allow=["example.org"], deny=["evil.example.org"]
    )


async def test_allow_list_never_opens_a_blocked_address() -> None:
    await refused("http://internal.test/", ADDRESS_BLOCKED, allow=["internal.test", "10.0.0.0/8"])
    await refused("http://127.0.0.1/", ADDRESS_BLOCKED, allow=["127.0.0.0/8"])


def test_malformed_rules_are_refused() -> None:
    with pytest.raises(ValueError):
        parse_rules(["http://example.org/path"])


@pytest.mark.parametrize("entry", ["user@example.org", "exa mple.org", "example.org?x", "[::1"])
def test_more_malformed_rules_are_refused(entry: str) -> None:
    with pytest.raises(ValueError):
        parse_rules([entry])


# Review of Step 2.12: an IPv6 address that only carries an IPv4 one is that IPv4 address to the
# deny and allow lists, and IPv6 outside global unicast space is never fetched.


@pytest.mark.parametrize(
    "url",
    [
        "http://[::ffff:93.184.216.34]/",
        "http://[::ffff:5db8:d822]/",
        "http://[64:ff9b::5db8:d822]/",
        "http://[2002:5db8:d822::1]/",
    ],
)
async def test_deny_list_network_covers_the_ipv6_forms_of_its_addresses(url: str) -> None:
    await refused(url, HOST_DENIED, deny=["93.184.216.0/24"])


async def test_deny_list_network_covers_a_host_resolving_to_a_mapped_address() -> None:
    resolver = FakeResolver({"public.test": [["::ffff:93.184.216.34"]]})
    await refused("http://public.test/", HOST_DENIED, deny=["93.184.216.0/24"], resolver=resolver)


async def test_allow_list_network_covers_the_mapped_form_and_nothing_else() -> None:
    allowed = policy(allow=["93.184.216.0/24"])
    assert (await allowed.check("http://[::ffff:93.184.216.34]/")).host
    await refused("http://[::ffff:151.101.1.1]/", HOST_NOT_ALLOWED, allow=["93.184.216.0/24"])


async def test_deny_list_domain_is_compared_in_its_idna_form() -> None:
    await refused("http://bücher.example/", HOST_DENIED, deny=["bücher.example"])
    await refused("http://xn--bcher-kva.example/", HOST_DENIED, deny=["*.BÜCHER.example."])
    assert parse_rules(["Bücher.example"])[0].domain == "xn--bcher-kva.example"


@pytest.mark.parametrize(
    "address",
    [
        "::ffff:0:7f00:1",  # IPv4-translated (SIIT) 127.0.0.1
        "::ffff:0:a9fe:a9fe",  # … and the metadata address
        "::ffff:0:0:7f00:1",
        "0:0:0:1::7f00:1",
        "5f00::1",  # SRv6 SIDs
        "4000::1",
        "e000::1",
    ],
)
async def test_ipv6_outside_global_unicast_space_is_blocked(address: str) -> None:
    assert blocked_reason(ipaddress.ip_address(address)) is not None
    await refused(f"http://[{address}]/", ADDRESS_BLOCKED)


def test_policy_from_settings() -> None:
    settings = Settings(egress_allow="example.org", egress_deny="evil.example.org, 1.2.3.0/24")
    built = EgressPolicy.from_settings(settings)
    assert [rule.domain for rule in built.allow] == ["example.org"]
    assert built.deny[0].domain == "evil.example.org"
    assert str(built.deny[1].network) == "1.2.3.0/24"
    assert built.ip_check is blocked_reason
    assert built.max_bytes == MAX_BYTES == 2 * 1024 * 1024
    assert built.timeout == 10.0


# ------------------------------------------------------------------------------------------
# A recording network: canned HTTP/1.1 answers per connected address
# ------------------------------------------------------------------------------------------


def http_response(
    status: int = 200,
    body: bytes = b"hello",
    headers: dict[str, str] | None = None,
    *,
    chunked: bool = False,
) -> list[bytes]:
    head = {"Content-Type": "text/plain"} | (headers or {})
    if chunked:
        head["Transfer-Encoding"] = "chunked"
    elif "Content-Length" not in head:
        head["Content-Length"] = str(len(body))
    lines = [f"HTTP/1.1 {status} X"] + [f"{k}: {v}" for k, v in head.items()]
    start = ("\r\n".join(lines) + "\r\n\r\n").encode()
    return [start, body] if body else [start]


def chunked_body(chunk: bytes, count: int) -> Iterator[bytes]:
    for _ in range(count):
        yield f"{len(chunk):x}\r\n".encode() + chunk + b"\r\n"
    yield b"0\r\n\r\n"


class RecordingStream(httpcore.AsyncNetworkStream):
    def __init__(self, chunks: Iterable[bytes], network: Network, slow: bool) -> None:
        self._chunks = iter(chunks)
        self.network = network
        self.slow = slow

    async def read(self, max_bytes: int, timeout: float | None = None) -> bytes:  # noqa: ASYNC109 - httpcore interface
        if self.slow:
            await asyncio.sleep(3600)
        self.network.reads += 1
        return next(self._chunks, b"")

    async def write(self, buffer: bytes, timeout: float | None = None) -> None:  # noqa: ASYNC109 - httpcore interface
        self.network.written.append(buffer)

    async def aclose(self) -> None:
        pass

    async def start_tls(
        self,
        ssl_context: Any,
        server_hostname: str | None = None,
        timeout: float | None = None,  # noqa: ASYNC109 - httpcore interface
    ) -> httpcore.AsyncNetworkStream:
        self.network.sni.append(server_hostname)
        return self

    def get_extra_info(self, info: str) -> Any:
        return None


class Network(httpcore.AsyncNetworkBackend):
    """Answers per connected address with the next canned response; records everything."""

    def __init__(self, answers: dict[str, list[Iterable[bytes]]], *, slow: bool = False) -> None:
        self.answers = answers
        self.connects: list[tuple[str, int]] = []
        self.written: list[bytes] = []
        self.sni: list[str | None] = []
        self.reads = 0
        self.slow = slow

    async def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,  # noqa: ASYNC109 - httpcore interface
        local_address: str | None = None,
        socket_options: Iterable[Any] | None = None,
    ) -> httpcore.AsyncNetworkStream:
        self.connects.append((host, port))
        queue = self.answers.get(host)
        if not queue:
            raise httpcore.ConnectError(f"nothing at {host}")
        return RecordingStream(queue.pop(0), self, self.slow)

    async def sleep(self, seconds: float) -> None:
        await asyncio.sleep(seconds)

    @property
    def request_head(self) -> str:
        return b"".join(self.written).decode("latin-1")


async def fetch_through(
    network: Network, url: str, *, method: str = "GET", **kwargs: Any
) -> egress.Fetched:
    built = policy(**kwargs)
    return await built.fetch(url, method=method, backend=PinnedBackend(built.ip_check, network))


async def fetch_refused(network: Network, url: str, code: str, **kwargs: Any) -> EgressError:
    with pytest.raises(EgressError) as raised:
        await fetch_through(network, url, **kwargs)
    assert raised.value.code == code, raised.value.params
    return raised.value


# ------------------------------------------------------------------------------------------
# Pinning
# ------------------------------------------------------------------------------------------


async def test_connects_to_the_checked_address_with_the_original_host() -> None:
    network = Network({PUBLIC: [http_response(body=b"ok")]})
    fetched = await fetch_through(network, "http://public.test/page")
    assert fetched.status == 200
    assert fetched.content == b"ok"
    assert network.connects == [(PUBLIC, 80)]
    assert "Host: public.test\r\n" in network.request_head
    assert "User-Agent: Laertes-Introspection/1.0" in network.request_head
    assert "Cookie" not in network.request_head
    assert "Authorization" not in network.request_head


async def test_tls_keeps_the_host_name_for_sni() -> None:
    network = Network({PUBLIC: [http_response()]})
    await fetch_through(network, "https://public.test/")
    assert network.connects == [(PUBLIC, 443)]
    assert network.sni == ["public.test"]


async def test_dns_is_resolved_once_per_hop_defeating_rebinding() -> None:
    # The first answer is public, any later one private: a second lookup would connect inside.
    resolver = FakeResolver({"public.test": [[PUBLIC], ["127.0.0.1"], ["127.0.0.1"]]})
    network = Network({PUBLIC: [http_response()]})
    await fetch_through(network, "http://public.test/", resolver=resolver)
    assert resolver.calls == ["public.test"]
    assert network.connects == [(PUBLIC, 80)]


async def test_backend_refuses_an_unpinned_host() -> None:
    backend = PinnedBackend(inner=Network({}))
    with pytest.raises(httpcore.ConnectError):
        await backend.connect_tcp("public.test", 80)
    backend.pin("public.test", 80, ipaddress.ip_address("127.0.0.1"))
    with pytest.raises(httpcore.ConnectError):  # pinned to a blocked address: still refused
        await backend.connect_tcp("public.test", 80)
    with pytest.raises(httpcore.ConnectError):
        await backend.connect_unix_socket("/var/run/docker.sock")


def test_pinned_transport_uses_the_pinned_backend() -> None:
    backend = PinnedBackend()
    transport = PinnedTransport(backend)
    assert transport._pool._network_backend is backend  # noqa: SLF001
    assert transport.backend is backend


async def test_proxy_environment_is_ignored(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HTTP_PROXY", "http://10.9.9.9:3128")
    monkeypatch.setenv("HTTPS_PROXY", "http://10.9.9.9:3128")
    monkeypatch.setenv("ALL_PROXY", "http://10.9.9.9:3128")
    network = Network({PUBLIC: [http_response()]})
    await fetch_through(network, "http://public.test/")
    assert network.connects == [(PUBLIC, 80)]
    client = policy().client(PinnedBackend())
    assert client._trust_env is False  # noqa: SLF001
    await client.aclose()


# ------------------------------------------------------------------------------------------
# Redirects
# ------------------------------------------------------------------------------------------


def redirect(location: str, status: int = 302) -> list[bytes]:
    return http_response(status, b"", {"Location": location})


@pytest.mark.parametrize(
    ("location", "code"),
    [
        ("http://internal.test/", ADDRESS_BLOCKED),
        ("http://169.254.169.254/latest/meta-data/iam/", ADDRESS_BLOCKED),
        ("http://[::ffff:a9fe:a9fe]/", ADDRESS_BLOCKED),
        ("http://2130706433/", ADDRESS_BLOCKED),
        ("http://localhost:8000/internal/", ADDRESS_BLOCKED),
        ("file:///etc/passwd", SCHEME_NOT_ALLOWED),
        ("gopher://public.test/", SCHEME_NOT_ALLOWED),
        ("http://user:pw@other.test/", USERINFO_NOT_ALLOWED),
        ("http://nowhere.test/", HOST_UNRESOLVED),
    ],
)
async def test_every_redirect_hop_is_checked(location: str, code: str) -> None:
    network = Network({PUBLIC: [redirect(location)]})
    await fetch_refused(network, "http://public.test/start", code)
    assert network.connects == [(PUBLIC, 80)]  # nothing after the refused hop


async def test_redirect_hop_against_the_deny_list() -> None:
    network = Network({PUBLIC: [redirect("http://other.test/")]})
    await fetch_refused(network, "http://public.test/", HOST_DENIED, deny=["other.test"])


async def test_redirects_are_followed_to_a_checked_host() -> None:
    network = Network(
        {
            PUBLIC: [redirect("http://other.test/next", 301), redirect("/final", 307)],
            PUBLIC_2: [redirect("http://public.test/final", 303)],
        }
    )
    network.answers[PUBLIC].append(http_response(body=b"done"))
    fetched = await fetch_through(network, "http://public.test/")
    assert fetched.content == b"done"
    assert fetched.url == "http://public.test/final"
    assert fetched.redirects == (
        "http://other.test/next",
        "http://public.test/final",
        "http://public.test/final",
    )
    assert network.connects == [(PUBLIC, 80), (PUBLIC_2, 80), (PUBLIC, 80), (PUBLIC, 80)]


async def test_redirect_cap() -> None:
    network = Network({PUBLIC: [redirect(f"http://public.test/{n}") for n in range(10)]})
    error = await fetch_refused(network, "http://public.test/", TOO_MANY_REDIRECTS)
    assert error.params == {"max": egress.MAX_REDIRECTS}
    assert len(network.connects) <= egress.MAX_REDIRECTS + 1


# ------------------------------------------------------------------------------------------
# Size and time
# ------------------------------------------------------------------------------------------


async def test_declared_length_over_the_cap_is_refused_before_reading() -> None:
    big = http_response(headers={"Content-Length": str(MAX_BYTES + 1)}, body=b"")
    network = Network({PUBLIC: [big]})
    await fetch_refused(network, "http://public.test/", TOO_LARGE)


async def test_streamed_body_is_cut_off_while_reading() -> None:
    chunk = b"x" * 65536
    count = 64  # 4 MiB on offer
    network = Network(
        {PUBLIC: [[http_response(chunked=True, body=b"")[0], *chunked_body(chunk, count)]]}
    )
    await fetch_refused(network, "http://public.test/", TOO_LARGE)
    # It stopped once past 2 MiB: about 32 chunks read, not 64.
    assert network.reads < count


async def test_body_at_the_cap_is_read() -> None:
    body = b"y" * MAX_BYTES
    network = Network({PUBLIC: [http_response(body=body)]})
    assert len((await fetch_through(network, "http://public.test/")).content) == MAX_BYTES


async def test_gzip_bomb_is_cut_off_after_decoding() -> None:
    bomb = gzip.compress(b"\0" * (20 * MAX_BYTES))
    assert len(bomb) < MAX_BYTES
    network = Network({PUBLIC: [http_response(body=bomb, headers={"Content-Encoding": "gzip"})]})
    await fetch_refused(network, "http://public.test/", TOO_LARGE)


async def test_gzip_body_is_decoded() -> None:
    body = gzip.compress(b"<html>hi</html>")
    network = Network({PUBLIC: [http_response(body=body, headers={"Content-Encoding": "gzip"})]})
    assert (await fetch_through(network, "http://public.test/")).content == b"<html>hi</html>"


async def test_unsupported_encoding() -> None:
    network = Network({PUBLIC: [http_response(headers={"Content-Encoding": "br"})]})
    await fetch_refused(network, "http://public.test/", UNSUPPORTED_ENCODING)


async def test_total_timeout() -> None:
    network = Network({PUBLIC: [http_response()]}, slow=True)
    await fetch_refused(network, "http://public.test/", TIMED_OUT, timeout=0.2)


async def test_slow_dns_counts_against_the_timeout() -> None:
    async def slow(host: str, port: int) -> Sequence[IPAddress]:
        await asyncio.sleep(3600)
        return []

    await fetch_refused(Network({}), "http://public.test/", TIMED_OUT, resolver=slow, timeout=0.2)


async def test_connection_failure() -> None:
    error = await fetch_refused(Network({}), "http://public.test/", FETCH_FAILED)
    assert error.params == {"host": "public.test"}


async def test_head_reads_no_body() -> None:
    network = Network({PUBLIC: [http_response(headers={"Content-Length": "999999999"}, body=b"")]})
    fetched = await fetch_through(network, "http://public.test/", method="HEAD")
    assert fetched.status == 200
    assert fetched.content == b""
    assert network.request_head.startswith("HEAD / HTTP/1.1")


# ------------------------------------------------------------------------------------------
# A real socket: a stub server on loopback
# ------------------------------------------------------------------------------------------


def loopback_only(address: IPAddress) -> str | None:
    """A test ``ip_check`` that lets the stub server on 127.0.0.1 through, nothing else."""
    return None if address == ipaddress.IPv4Address("127.0.0.1") else "test: not the stub"


async def stub_server(
    handler: Callable[[str], bytes],
) -> tuple[asyncio.Server, int, list[str]]:
    seen: list[str] = []

    async def serve(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        head = (await reader.readuntil(b"\r\n\r\n")).decode("latin-1")
        seen.append(head)
        writer.write(handler(head))
        await writer.drain()
        writer.close()

    server = await asyncio.start_server(serve, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    return server, port, seen


async def test_real_socket_pins_and_keeps_host() -> None:
    def answer(head: str) -> bytes:
        return b"".join(http_response(body=b"from the stub"))

    server, port, seen = await stub_server(answer)
    async with server:
        resolver = FakeResolver({"public.test": [["127.0.0.1"]]})
        built = policy(resolver=resolver, ip_check=loopback_only)
        fetched = await built.fetch(f"http://public.test:{port}/x")
        assert fetched.content == b"from the stub"
        assert f"Host: public.test:{port}\r\n" in seen[0]
        # The production check refuses the same server.
        with pytest.raises(EgressError) as raised:
            await policy(resolver=FakeResolver({"public.test": [["127.0.0.1"]]})).fetch(
                f"http://public.test:{port}/x"
            )
        assert raised.value.code == ADDRESS_BLOCKED
        assert len(seen) == 1


async def test_real_socket_redirect_to_another_private_host_is_refused() -> None:
    def answer(head: str) -> bytes:
        return b"".join(redirect("http://internal.test/admin"))

    server, port, seen = await stub_server(answer)
    async with server:
        resolver = FakeResolver({"public.test": [["127.0.0.1"]]})
        built = policy(resolver=resolver, ip_check=loopback_only)
        with pytest.raises(EgressError) as raised:
            await built.fetch(f"http://public.test:{port}/")
        assert raised.value.code == ADDRESS_BLOCKED
        assert len(seen) == 1
