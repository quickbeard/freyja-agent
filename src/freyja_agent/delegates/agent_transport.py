"""Where a connection to an agent may go, and which certificates it trusts (feature 006,
FR-005a, FR-018, research R3, R4).

An agent at a remote address is reached through ``CheckedTransport``. Its connection pool
connects through ``CheckedBackend``. Each time a connection is opened, the backend resolves
the host and judges every address the name leads to. When any of them is a loopback,
unspecified, or link-local address, in whatever form it is written, nothing is dialled
(``ForbiddenDestination``). Otherwise the backend dials the checked addresses themselves, in
the order they were resolved, so the connection goes where the check looked.

TLS still uses the address's own host name to choose and to check the certificate, since
httpcore gives it as the server name whatever address was dialled. A connection the pool
keeps open and uses again leads where it was checked. Resolving and dialling happen inside
the request that opens the connection, so they count within its time limit.

Every agent's TLS, local or remote, is checked against the machine's own trust store
(``trusted_context``), and no setting turns that off.
"""

import ipaddress
import os
import socket
import ssl
from collections.abc import Awaitable, Callable, Iterable
from typing import cast

import anyio
import httpcore
import httpx

from freyja_agent.config import is_forbidden_destination

# Resolves a host and port to the IP addresses it leads to, in order. The tests swap it.
Resolve = Callable[[str, int], Awaitable[list[str]]]

FORBIDDEN = "The agent's host leads to an address agents may not be at."


class ForbiddenDestination(httpcore.ConnectError):
    """A connection refused before it was made: the host leads to a loopback, unspecified,
    or link-local address (FR-005a). The message is fixed and names no host or address."""

    def __init__(self) -> None:
        super().__init__(FORBIDDEN)


async def resolve(host: str, port: int) -> list[str]:
    """The addresses ``host`` leads to, each once, in the order the resolver gave them."""
    found = await anyio.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    seen: dict[str, None] = {}
    for *_, sockaddr in found:
        seen.setdefault(str(sockaddr[0]), None)
    return list(seen)


def _parsed(addresses: Iterable[str]) -> list[ipaddress.IPv4Address | ipaddress.IPv6Address]:
    # A zone (``fe80::1%eth0``) is dropped before parsing; the address is judged without it.
    return [ipaddress.ip_address(address.partition("%")[0]) for address in addresses]


class CheckedBackend(httpcore.AsyncNetworkBackend):
    """A network backend that dials only where it checked a remote agent's host leads."""

    def __init__(self, inner: httpcore.AsyncNetworkBackend, resolve: Resolve = resolve) -> None:
        self._inner = inner
        self._resolve = resolve

    async def connect_tcp(
        self,
        host: str,
        port: int,
        # httpcore's interface names it and passes it by keyword, so it keeps the name.
        timeout: float | None = None,  # noqa: ASYNC109 - httpcore's signature
        local_address: str | None = None,
        socket_options: Iterable[httpcore.SOCKET_OPTION] | None = None,
    ) -> httpcore.AsyncNetworkStream:
        try:
            with anyio.fail_after(timeout):
                addresses = _parsed(await self._resolve(host, port))
        except TimeoutError:
            raise httpcore.ConnectTimeout("The agent's host was not resolved in time.") from None
        except OSError as exc:
            # socket.gaierror among them; kept as the cause, which says what kind of failure.
            raise httpcore.ConnectError("The agent's host name could not be resolved.") from exc
        except ValueError:
            raise httpcore.ConnectError("The agent's host name could not be resolved.") from None
        if not addresses or any(is_forbidden_destination(address) for address in addresses):
            raise ForbiddenDestination
        failed: Exception | None = None
        for address in addresses:
            try:
                return await self._inner.connect_tcp(
                    str(address),
                    port,
                    timeout=timeout,
                    local_address=local_address,
                    socket_options=socket_options,
                )
            except (httpcore.ConnectError, httpcore.ConnectTimeout) as exc:
                failed = exc
        if failed is None:  # never: addresses is not empty
            raise ForbiddenDestination
        raise failed

    async def connect_unix_socket(
        self,
        path: str,
        timeout: float | None = None,  # noqa: ASYNC109 - httpcore's signature
        socket_options: Iterable[httpcore.SOCKET_OPTION] | None = None,
    ) -> httpcore.AsyncNetworkStream:
        del path, timeout, socket_options  # an agent is never at a socket file
        raise ForbiddenDestination

    async def sleep(self, seconds: float) -> None:
        await self._inner.sleep(seconds)


def _anyio_backend() -> httpcore.AsyncNetworkBackend:
    """httpcore's own backend over anyio, which httpx's transport uses too. httpcore declares
    ``AnyIOBackend`` twice, and a type checker reads the stand-in it defines for when anyio is
    missing, a class with no methods; with anyio installed it is the real backend."""
    return cast(httpcore.AsyncNetworkBackend, httpcore.AnyIOBackend())


# One context for each place the trust store is read from: reading it parses every
# authority, which is not done again for each card read and each link.
_CONTEXTS: dict[tuple[str | None, str | None], ssl.SSLContext] = {}


def trusted_context() -> ssl.SSLContext:
    """The TLS context of every agent: the machine's trust store, with the host name checked
    (FR-018). httpx's default would trust certifi's bundle alone. ``SSL_CERT_FILE`` and
    ``SSL_CERT_DIR`` say where an installed authority is, as for any program on the
    machine."""
    where = (os.environ.get("SSL_CERT_FILE"), os.environ.get("SSL_CERT_DIR"))
    context = _CONTEXTS.get(where)
    if context is None:
        context = _CONTEXTS[where] = ssl.create_default_context()
    return context


class CheckedTransport(httpx.AsyncHTTPTransport):
    """The transport of an agent at a remote address: the pool of ``httpx``'s own transport,
    replaced by one that connects through ``CheckedBackend`` with the machine's trust."""

    def __init__(
        self,
        *,
        inner: httpcore.AsyncNetworkBackend | None = None,
        resolve: Resolve = resolve,
    ) -> None:
        context = trusted_context()
        super().__init__(verify=context, trust_env=False)
        limits = httpx.Limits(max_connections=100, max_keepalive_connections=20)
        # httpx's transport takes no network backend, so its pool, which it builds and uses
        # as ``_pool``, is replaced by one that has the checked backend.
        # tests/test_agent_transport.py fails when an httpx release stops using it.
        self._pool = httpcore.AsyncConnectionPool(
            ssl_context=context,
            max_connections=limits.max_connections,
            max_keepalive_connections=limits.max_keepalive_connections,
            keepalive_expiry=limits.keepalive_expiry,
            network_backend=CheckedBackend(inner or _anyio_backend(), resolve),
        )
