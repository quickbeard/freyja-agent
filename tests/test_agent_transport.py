"""Where a connection to a remote agent may go, and which certificates are trusted (feature
006, FR-005a, FR-018, SC-013, SC-014; research R3, R4, R16).

``CheckedBackend`` is driven with a resolver and an inner backend of the test's own: the
resolver says where a name leads, and the inner backend records what it was asked to dial
and dials a listener on loopback in its place. So no network and no name service are used,
and the forbidden-destination check is passed by the seam, not by the loopback address the
listeners are on. Trust is tested with an authority this file makes with ``cryptography``,
named to the process through ``SSL_CERT_FILE`` as an authority installed on the machine is.
"""

import asyncio
import datetime
import socket
import ssl
from collections.abc import AsyncIterator, Awaitable, Callable, Iterable
from contextlib import asynccontextmanager
from pathlib import Path

import httpcore
import httpx
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from freyja_agent.delegates.a2a_agents import default_transport
from freyja_agent.delegates.agent_transport import (
    CheckedBackend,
    CheckedTransport,
    ForbiddenDestination,
)

HOST = "remote-agents.example"
ALLOWED = "192.0.2.10"  # an address of the documentation range, never dialled for real


class Dialler(httpcore.AsyncNetworkBackend):
    """Records each address it is asked to dial, and dials the listener on loopback instead.

    Addresses in ``down`` fail as a refused connection would."""

    def __init__(self, port: int | None = None, down: Iterable[str] = ()) -> None:
        self.asked: list[str] = []
        self._port = port
        self._down = set(down)
        self._real = httpcore.AnyIOBackend()

    async def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,  # noqa: ASYNC109 - httpcore's signature
        local_address: str | None = None,
        socket_options: Iterable[httpcore.SOCKET_OPTION] | None = None,
    ) -> httpcore.AsyncNetworkStream:
        self.asked.append(host)
        if host in self._down or self._port is None:
            raise httpcore.ConnectError("refused")
        return await self._real.connect_tcp("127.0.0.1", self._port, timeout=timeout)  # pyright: ignore[reportAttributeAccessIssue] - httpcore's stand-in class for a missing anyio hides the real one's methods

    async def connect_unix_socket(
        self,
        path: str,
        timeout: float | None = None,  # noqa: ASYNC109 - httpcore's signature
        socket_options: Iterable[httpcore.SOCKET_OPTION] | None = None,
    ) -> httpcore.AsyncNetworkStream:
        raise AssertionError("never asked")

    async def sleep(self, seconds: float) -> None:
        await asyncio.sleep(seconds)


def resolver(*answers: list[str]) -> tuple[Callable[[str, int], Awaitable[list[str]]], list[str]]:
    """A resolver that gives the answers in turn, the last one again, and counts its calls."""
    calls: list[str] = []

    async def resolve(host: str, port: int) -> list[str]:
        calls.append(host)
        return answers[min(len(calls), len(answers)) - 1]

    return resolve, calls


# Part 1 (T005): where a connection may go.


@pytest.mark.parametrize(
    "address",
    [
        "127.0.0.1",
        "127.8.9.10",
        "::1",
        "0.0.0.0",  # noqa: S104 - an address that is refused, not one that is bound
        "0.1.2.3",
        "::",
        "169.254.169.254",
        "fe80::1",
        "fe80::1%eth0",
        "::ffff:127.0.0.1",
        "2002:7f00:1::",  # 6to4 of 127.0.0.1
        "2001:0:4136:e378:8000:63bf:80ff:fffe",  # Teredo whose client is 127.0.0.1
    ],
)
async def test_a_name_that_leads_to_a_forbidden_address_is_refused_and_nothing_is_dialled(
    address: str,
) -> None:
    inner = Dialler()
    resolve, _ = resolver([address])
    with pytest.raises(ForbiddenDestination) as refused:
        await CheckedBackend(inner, resolve).connect_tcp(HOST, 9443)
    assert inner.asked == []
    assert HOST not in str(refused.value) and address not in str(refused.value)


async def test_a_name_that_leads_to_one_allowed_and_one_forbidden_address_is_refused() -> None:
    inner = Dialler()
    resolve, _ = resolver([ALLOWED, "127.0.0.1"])
    with pytest.raises(ForbiddenDestination):
        await CheckedBackend(inner, resolve).connect_tcp(HOST, 9443)
    assert inner.asked == []


async def test_the_checked_addresses_are_dialled_in_order_the_next_when_one_fails() -> None:
    async with listener() as port:
        inner = Dialler(port, down={ALLOWED})
        resolve, _ = resolver([ALLOWED, "192.0.2.11"])
        stream = await CheckedBackend(inner, resolve).connect_tcp(HOST, 9443)
        await stream.aclose()
    assert inner.asked == [ALLOWED, "192.0.2.11"]


async def test_when_every_checked_address_fails_the_last_failure_is_raised() -> None:
    inner = Dialler(None)
    resolve, _ = resolver([ALLOWED, "192.0.2.11"])
    with pytest.raises(httpcore.ConnectError):
        await CheckedBackend(inner, resolve).connect_tcp(HOST, 9443)
    assert inner.asked == [ALLOWED, "192.0.2.11"]


async def test_every_connection_is_checked_again_when_a_name_comes_to_lead_elsewhere() -> None:
    async with listener() as port:
        inner = Dialler(port)
        resolve, calls = resolver([ALLOWED], ["127.0.0.1"])
        backend = CheckedBackend(inner, resolve)
        stream = await backend.connect_tcp(HOST, 9443)
        await stream.aclose()
        with pytest.raises(ForbiddenDestination):
            await backend.connect_tcp(HOST, 9443)
    assert calls == [HOST, HOST]
    assert inner.asked == [ALLOWED]


async def test_a_connection_the_pool_keeps_open_is_used_again_without_resolving() -> None:
    async with listener() as port:
        resolve, calls = resolver([ALLOWED])
        async with httpx.AsyncClient(
            transport=CheckedTransport(inner=Dialler(port), resolve=resolve)
        ) as client:
            first = await client.get(f"http://{HOST}:{port}/a")
            second = await client.get(f"http://{HOST}:{port}/b")
    assert (first.status_code, second.status_code) == (200, 200)
    assert calls == [HOST]


async def test_the_transport_of_a_remote_agent_connects_through_the_check() -> None:
    # Pins httpx's ``_pool``, which ``CheckedTransport`` replaces (research R3): when an httpx
    # release stops using it, the request below goes out unchecked and this fails.
    resolve, calls = resolver(["127.0.0.1"])
    async with httpx.AsyncClient(
        transport=CheckedTransport(inner=Dialler(1), resolve=resolve)
    ) as client:
        with pytest.raises(httpx.ConnectError) as refused:
            await client.get(f"http://{HOST}:9443/")
    assert calls == [HOST]
    assert isinstance(refused.value.__cause__, ForbiddenDestination)


def test_a_remote_address_gets_the_checked_transport_and_a_local_one_does_not() -> None:
    assert isinstance(default_transport("stub", f"https://{HOST}:9443"), CheckedTransport)
    local = default_transport("stub", "http://127.0.0.1:9998")
    assert isinstance(local, httpx.AsyncHTTPTransport)
    assert not isinstance(local, CheckedTransport)


async def test_a_name_that_does_not_resolve_keeps_its_kind_in_the_cause() -> None:
    async def unknown(host: str, port: int) -> list[str]:
        raise socket.gaierror(socket.EAI_NONAME, "Name or service not known")

    async with httpx.AsyncClient(
        transport=CheckedTransport(inner=Dialler(1), resolve=unknown)
    ) as client:
        with pytest.raises(httpx.ConnectError) as refused:
            await client.get(f"http://{HOST}:9443/")
    assert any(isinstance(found, socket.gaierror) for found in _causes(refused.value))


async def test_resolving_counts_within_the_time_limits() -> None:
    async def never(host: str, port: int) -> list[str]:
        await asyncio.Event().wait()
        return []

    with pytest.raises(httpcore.ConnectTimeout):
        await CheckedBackend(Dialler(), never).connect_tcp(HOST, 9443, timeout=0.05)
    async with httpx.AsyncClient(transport=CheckedTransport(inner=Dialler(), resolve=never)) as c:
        with pytest.raises(TimeoutError):
            async with asyncio.timeout(0.05):
                await c.get(f"http://{HOST}:9443/", timeout=None)


async def test_a_socket_file_is_never_connected_to() -> None:
    with pytest.raises(ForbiddenDestination):
        await CheckedBackend(Dialler()).connect_unix_socket("/run/agent.sock")


# Part 2 (T006): which certificates are trusted.


def _name(common: str) -> x509.Name:
    return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, common)])


def _certificate(
    subject: str,
    issuer_key: ec.EllipticCurvePrivateKey,
    key: ec.EllipticCurvePrivateKey,
    *,
    issuer: str,
    authority: bool,
    names: list[str],
) -> x509.Certificate:
    now = datetime.datetime.now(datetime.UTC)
    built = (
        x509.CertificateBuilder()
        .subject_name(_name(subject))
        .issuer_name(_name(issuer))
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(minutes=5))
        .not_valid_after(now + datetime.timedelta(hours=1))
        .add_extension(x509.BasicConstraints(ca=authority, path_length=None), critical=True)
    )
    if names:
        built = built.add_extension(
            x509.SubjectAlternativeName([x509.DNSName(name) for name in names]), critical=False
        )
    if authority:
        built = built.add_extension(
            x509.KeyUsage(
                digital_signature=True,
                content_commitment=False,
                key_encipherment=False,
                data_encipherment=False,
                key_agreement=False,
                key_cert_sign=True,
                crl_sign=True,
                encipher_only=False,
                decipher_only=False,
            ),
            critical=True,
        )
    return built.sign(issuer_key, hashes.SHA256())


@pytest.fixture
def authority(tmp_path: Path) -> dict[str, Path]:
    """An authority, and a certificate it signed for each of three names, as files."""
    root_key = ec.generate_private_key(ec.SECP256R1())
    root = _certificate(
        "Test Authority", root_key, root_key, issuer="Test Authority", authority=True, names=[]
    )
    (tmp_path / "ca.pem").write_bytes(root.public_bytes(serialization.Encoding.PEM))
    files = {"ca": tmp_path / "ca.pem"}
    for name in (HOST, "other.example", "localhost"):
        key = ec.generate_private_key(ec.SECP256R1())
        cert = _certificate(
            name, root_key, key, issuer="Test Authority", authority=False, names=[name]
        )
        path = tmp_path / f"{name}.pem"
        path.write_bytes(
            cert.public_bytes(serialization.Encoding.PEM)
            + key.private_bytes(
                serialization.Encoding.PEM,
                serialization.PrivateFormat.PKCS8,
                serialization.NoEncryption(),
            )
        )
        files[name] = path
    return files


async def _answer(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    try:
        while True:
            head = await reader.readuntil(b"\r\n\r\n")
            if not head:
                break
            writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nok")
            await writer.drain()
    except (asyncio.IncompleteReadError, ConnectionError, ssl.SSLError):
        pass
    finally:
        writer.close()


@asynccontextmanager
async def listener(certificate: Path | None = None) -> AsyncIterator[int]:
    """An HTTP listener on loopback, with TLS when given a certificate; yields its port."""
    context = None
    if certificate is not None:
        context = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
        context.load_cert_chain(certificate)
    server = await asyncio.start_server(_answer, "127.0.0.1", 0, ssl=context)
    try:
        yield server.sockets[0].getsockname()[1]
    finally:
        server.close()
        await server.wait_closed()


def _causes(error: BaseException) -> list[BaseException]:
    found, cause = [], error.__cause__ or error.__context__
    while cause is not None:
        found.append(cause)
        cause = cause.__cause__ or cause.__context__
    return found


async def _get(url: str, transport: httpx.AsyncBaseTransport) -> httpx.Response:
    async with httpx.AsyncClient(transport=transport) as client:
        return await client.get(url)


async def test_an_agent_whose_certificate_an_installed_authority_signed_is_reached(
    authority: dict[str, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SSL_CERT_FILE", str(authority["ca"]))
    async with listener(authority[HOST]) as port:
        resolve, _ = resolver([ALLOWED])
        answered = await _get(
            f"https://{HOST}:{port}/", CheckedTransport(inner=Dialler(port), resolve=resolve)
        )
    assert answered.status_code == 200


async def test_a_certificate_for_another_host_is_refused(
    authority: dict[str, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SSL_CERT_FILE", str(authority["ca"]))
    async with listener(authority["other.example"]) as port:
        resolve, _ = resolver([ALLOWED])
        with pytest.raises(httpx.ConnectError) as refused:
            await _get(
                f"https://{HOST}:{port}/", CheckedTransport(inner=Dialler(port), resolve=resolve)
            )
    assert any(isinstance(cause, ssl.SSLCertVerificationError) for cause in _causes(refused.value))


async def test_a_certificate_no_installed_authority_signed_is_refused(
    authority: dict[str, Path], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    empty = tmp_path / "none.pem"
    empty.write_text("")
    monkeypatch.setenv("SSL_CERT_FILE", str(empty))
    monkeypatch.setenv("SSL_CERT_DIR", str(tmp_path / "no-such-dir"))
    async with listener(authority[HOST]) as port:
        resolve, _ = resolver([ALLOWED])
        with pytest.raises(httpx.ConnectError) as refused:
            await _get(
                f"https://{HOST}:{port}/", CheckedTransport(inner=Dialler(port), resolve=resolve)
            )
    assert any(isinstance(cause, ssl.SSLCertVerificationError) for cause in _causes(refused.value))


async def test_a_local_agent_is_held_to_the_machine_s_trust_too(
    authority: dict[str, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    async with listener(authority["localhost"]) as port:
        url = f"https://localhost:{port}/"
        monkeypatch.setenv("SSL_CERT_FILE", str(authority["ca"]))
        assert (await _get(url, default_transport("stub", url))).status_code == 200
        monkeypatch.delenv("SSL_CERT_FILE")
        monkeypatch.setenv("SSL_CERT_DIR", "/nonexistent")
        with pytest.raises(httpx.ConnectError):
            # certifi, which httpx trusts by default, never signed the test's authority, so
            # this shows the machine's store is the one in use only together with the line
            # above it.
            await _get(url, default_transport("stub", url))
