from __future__ import annotations

import asyncio

import httpx


async def fetch_bytes(
    client: httpx.AsyncClient,
    semaphore: asyncio.Semaphore,
    url: str,
    max_bytes: int,
    headers: dict[str, str] | None = None,
) -> tuple[bytes, httpx.Headers, int]:
    async with semaphore, client.stream("GET", url, headers=headers) as response:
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


def safe_error(error: Exception) -> str:
    if isinstance(error, httpx.HTTPStatusError):
        return f"HTTP {error.response.status_code}"
    if isinstance(error, ValueError):
        return str(error)
    return type(error).__name__
