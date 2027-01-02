"""Pinned files fetched once into the data directory, verified before anything can read them."""

import asyncio
import hashlib
import logging
import os
import tempfile
from functools import partial
from pathlib import Path

import httpx

HTTP_TIMEOUT_SECONDS = 10

logger = logging.getLogger(__name__)


async def install_pinned(
    url: str, sha256: str, destination: Path, client: httpx.AsyncClient
) -> None:
    if destination.is_file() and await asyncio.to_thread(_sha256, destination) == sha256:
        return
    temporary = temporary_path(destination)
    digest = hashlib.sha256()
    try:
        logger.info("downloading %s", destination.name)
        async with client.stream(
            "GET", url, timeout=HTTP_TIMEOUT_SECONDS, follow_redirects=True
        ) as response:
            response.raise_for_status()
            with temporary.open("wb") as downloaded:
                async for chunk in response.aiter_bytes():
                    digest.update(chunk)
                    downloaded.write(chunk)
        if digest.hexdigest() != sha256:
            raise ValueError(f"checksum mismatch for {destination.name}")
        raise_if_cancelling()
        os.replace(temporary, destination)
    finally:
        temporary.unlink(missing_ok=True)


def temporary_path(destination: Path) -> Path:
    descriptor, name = tempfile.mkstemp(prefix=f".{destination.name}.", dir=destination.parent)
    os.close(descriptor)
    return Path(name)


def raise_if_cancelling() -> None:
    task = asyncio.current_task()
    if task is not None and task.cancelling():
        raise asyncio.CancelledError


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(partial(source.read, 1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()
