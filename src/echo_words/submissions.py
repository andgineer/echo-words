"""What a raw submission becomes, and which resends of it were already taken."""

import asyncio
import time
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from typing import Literal
from uuid import UUID

from echo_words.history import Entry

SUBMISSION_RECEIPT_TTL_SECONDS = 7 * 24 * 60 * 60
SUBMISSION_RECEIPT_LIMIT = 4096
SubmissionFingerprint = tuple[str, str, bool, str, Literal["unit"] | None, str | None, bool]
Clock = Callable[[], float]
SubmissionReceipt = tuple[SubmissionFingerprint, str, float]


class SubmissionRegistry:
    """Bounded process-local receipts for idempotent offline resends."""

    def __init__(
        self,
        *,
        ttl_seconds: float = SUBMISSION_RECEIPT_TTL_SECONDS,
        max_entries: int = SUBMISSION_RECEIPT_LIMIT,
        clock: Clock = time.monotonic,
    ) -> None:
        if ttl_seconds <= 0 or max_entries <= 0:
            raise ValueError("receipt TTL and limit must be positive")
        self._lock = asyncio.Lock()
        self._accepted: OrderedDict[UUID, SubmissionReceipt] = OrderedDict()
        self._ttl_seconds = ttl_seconds
        self._max_entries = max_entries
        self._clock = clock

    def _expire(self, now: float) -> None:
        cutoff = now - self._ttl_seconds
        while self._accepted:
            _request_id, (_fingerprint, _entry_id, accepted_at) = next(
                iter(self._accepted.items()),
            )
            if accepted_at > cutoff:
                return
            self._accepted.popitem(last=False)

    async def accept(
        self,
        request_id: UUID | None,
        fingerprint: SubmissionFingerprint,
        enqueue: Callable[[], Awaitable[Entry]],
    ) -> str:
        if request_id is None:
            return (await enqueue()).entry_id
        async with self._lock:
            now = self._clock()
            self._expire(now)
            accepted = self._accepted.get(request_id)
            if accepted is not None:
                accepted_fingerprint, entry_id, _accepted_at = accepted
                if accepted_fingerprint != fingerprint:
                    raise ValueError("request_id was already used for another submission")
                return entry_id
            entry = await enqueue()
            while len(self._accepted) >= self._max_entries:
                self._accepted.popitem(last=False)
            self._accepted[request_id] = (fingerprint, entry.entry_id, self._clock())
            return entry.entry_id
