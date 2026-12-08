from __future__ import annotations

import asyncio
import ipaddress
import socket
from urllib.parse import urljoin, urlsplit

import httpx

_REDIRECT_STATUSES = frozenset({301, 302, 303, 307, 308})
_MAX_REDIRECTS = 5
_NAT64_NET = ipaddress.IPv6Network("64:ff9b::/96")


def _parse_ip_literal(raw: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    cleaned = raw.strip("[]")
    if "%" in cleaned:
        cleaned = cleaned.split("%", 1)[0]
    try:
        return ipaddress.ip_address(cleaned)
    except ValueError:
        pass
    # Catch non-standard IPv4 numeric literals accepted by OS resolvers (e.g. 127.1, 0x7f000001, 2130706433, 0177.0.0.1).
    try:
        packed = socket.inet_aton(cleaned)
        return ipaddress.IPv4Address(packed)
    except OSError:
        return None


def _is_non_public_ip(raw: str) -> bool:
    ip = _parse_ip_literal(raw)
    if ip is None:
        return False
    if isinstance(ip, ipaddress.IPv6Address):
        for inner in (ip.ipv4_mapped, ip.sixtofour, ip.teredo[1] if ip.teredo else None):
            if inner is not None and not inner.is_global:
                return True
        # RFC 6052 well-known NAT64 prefix 64:ff9b::/96 embeds an IPv4 address in the low 32 bits.
        if ip in _NAT64_NET:
            embedded = ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
            if not embedded.is_global:
                return True
    return bool(
        not ip.is_global
        or ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    )


def validate_public_url(
    url: str,
    *,
    allow_private: bool = False,
    check_dns: bool = False,
) -> str:
    """Validate an HTTP(S) URL and reject private/loopback/link-local targets."""
    cleaned = url.strip()
    parts = urlsplit(cleaned)
    scheme = parts.scheme.lower()
    if scheme not in {"http", "https"}:
        raise ValueError(f"unsupported URL scheme: {scheme or 'missing'}")
    if parts.username or parts.password:
        raise ValueError("URL credentials are not allowed")
    hostname = (parts.hostname or "").strip().lower().rstrip(".")
    if not hostname:
        raise ValueError("URL must include a hostname")
    if not allow_private:
        if hostname == "localhost" or hostname.endswith((".localhost", ".local", ".internal")):
            raise ValueError(f"refusing request to local host: {hostname}")
        if _is_non_public_ip(hostname):
            raise ValueError(f"refusing request to non-public address: {hostname}")
        if check_dns:
            port = parts.port or (443 if scheme == "https" else 80)
            try:
                infos = socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)
            except OSError:
                infos = ()
            for info in infos:
                addr = str(info[4][0])
                if _is_non_public_ip(addr):
                    raise ValueError(f"refusing request resolving to non-public address: {hostname}")
    return cleaned


async def fetch_bytes(
    client: httpx.AsyncClient,
    semaphore: asyncio.Semaphore,
    url: str,
    max_bytes: int,
    headers: dict[str, str] | None = None,
    *,
    follow_redirects: bool | None = None,
    allow_private: bool = False,
) -> tuple[bytes, httpx.Headers, int]:
    is_mock = isinstance(getattr(client, "_transport", None), httpx.MockTransport)
    should_follow = bool(client.follow_redirects) if follow_redirects is None else follow_redirects
    current_url = url
    hop_headers = dict(headers) if headers else None

    async with semaphore:
        for _ in range(_MAX_REDIRECTS + 1):
            validated_url = validate_public_url(
                current_url,
                allow_private=allow_private,
                check_dns=(not is_mock and not allow_private),
            )
            async with client.stream(
                "GET", validated_url, headers=hop_headers, follow_redirects=False
            ) as response:
                if (
                    should_follow
                    and response.status_code in _REDIRECT_STATUSES
                    and (location := response.headers.get("location"))
                ):
                    next_url = urljoin(validated_url, location.strip())
                    prev_origin = (urlsplit(validated_url).scheme, urlsplit(validated_url).netloc)
                    next_origin = (urlsplit(next_url).scheme, urlsplit(next_url).netloc)
                    if prev_origin != next_origin and hop_headers:
                        hop_headers = {
                            key: value
                            for key, value in hop_headers.items()
                            if key.casefold() not in {"authorization", "cookie", "if-none-match", "if-modified-since"}
                        }
                    current_url = next_url
                    continue
                if response.status_code == 304:
                    return b"", response.headers, 304
                response.raise_for_status()
                content_length = response.headers.get("content-length")
                if content_length and content_length.isdigit() and int(content_length) > max_bytes:
                    raise ValueError(f"response exceeded {max_bytes} bytes")
                body = bytearray()
                async for chunk in response.aiter_bytes():
                    body.extend(chunk)
                    if len(body) > max_bytes:
                        raise ValueError(f"response exceeded {max_bytes} bytes")
                return bytes(body), response.headers, response.status_code
        raise ValueError(f"exceeded {_MAX_REDIRECTS} HTTP redirects")


def safe_error(error: Exception) -> str:
    if isinstance(error, httpx.HTTPStatusError):
        return f"HTTP {error.response.status_code}"
    if isinstance(error, ValueError):
        return str(error)
    return type(error).__name__
