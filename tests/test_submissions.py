import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import UUID

import pytest

from echo_words.submissions import SubmissionRegistry


@pytest.mark.anyio
async def test_submission_receipts_expire_on_a_deterministic_retry_window():
    now = [100.0]
    registry = SubmissionRegistry(ttl_seconds=10, max_entries=2, clock=lambda: now[0])
    enqueue = AsyncMock(return_value=SimpleNamespace(entry_id="first"))
    request_id = UUID("a7237d5b-2b51-443d-bdb7-1b6e4259d10a")
    fingerprint = ("en", "receive", False, "")

    assert await registry.accept(request_id, fingerprint, enqueue) == "first"
    now[0] = 109.0
    assert await registry.accept(request_id, fingerprint, enqueue) == "first"
    enqueue.return_value = SimpleNamespace(entry_id="after-expiry")
    now[0] = 110.0
    assert await registry.accept(request_id, fingerprint, enqueue) == "after-expiry"
    assert enqueue.await_count == 2


@pytest.mark.anyio
async def test_submission_receipts_evict_the_oldest_at_the_hard_limit():
    now = [100.0]
    registry = SubmissionRegistry(ttl_seconds=100, max_entries=2, clock=lambda: now[0])
    ids = [
        UUID("a7237d5b-2b51-443d-bdb7-1b6e4259d10a"),
        UUID("31471d2e-eb22-46ba-8544-401ea599ee3c"),
        UUID("dd0cf2cd-f176-46f4-8c3a-5730896d72c6"),
    ]
    enqueue = AsyncMock()
    for index, request_id in enumerate(ids):
        enqueue.return_value = SimpleNamespace(entry_id=f"entry-{index}")
        await registry.accept(request_id, ("en", f"word-{index}", False, ""), enqueue)
        now[0] += 1

    enqueue.return_value = SimpleNamespace(entry_id="oldest-again")
    result = await registry.accept(ids[0], ("en", "word-0", False, ""), enqueue)

    assert result == "oldest-again"
    assert enqueue.await_count == 4


@pytest.mark.anyio
async def test_submission_receipt_lock_coalesces_concurrent_same_id_retries():
    registry = SubmissionRegistry(ttl_seconds=10, max_entries=2)
    request_id = UUID("a7237d5b-2b51-443d-bdb7-1b6e4259d10a")
    started = asyncio.Event()
    release = asyncio.Event()

    async def enqueue():
        started.set()
        await release.wait()
        return SimpleNamespace(entry_id="one-entry")

    first = asyncio.create_task(registry.accept(request_id, ("en", "word", False, ""), enqueue))
    await started.wait()
    retry = asyncio.create_task(registry.accept(request_id, ("en", "word", False, ""), enqueue))
    release.set()

    assert await asyncio.gather(first, retry) == ["one-entry", "one-entry"]
