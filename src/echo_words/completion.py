"""One answer from its first step to its last: the pool, then the paid model if it must."""

import logging
import time
from collections.abc import AsyncGenerator, AsyncIterator, Callable
from contextlib import aclosing
from datetime import UTC, datetime

from echo_words.broker import BackendError, BudgetMissError
from echo_words.model_call import CallRecord, CallRequest
from echo_words.paid_step import PaidStep
from echo_words.pool_step import PoolStep

logger = logging.getLogger(__name__)


class Completion:
    """One answer: the deltas, who produced them, and the rating hook for that call."""

    def __init__(
        self,
        request: CallRequest,
        *,
        pool: PoolStep | None,
        paid: PaidStep,
        paid_refusal: Callable[[], BackendError | None],
        record: Callable[[CallRecord], None],
    ) -> None:
        self._request = request
        self._pool = pool
        self._paid = paid
        self._paid_refusal = paid_refusal
        self._record = record
        self._deltas: AsyncGenerator[str] | None = None
        # The step whose model is named, and the one whose text the bound speaks of:
        # they part only when the paid step fails over what the pool part-wrote.
        self._asked: PoolStep | PaidStep = pool or paid
        self._bounded = self._asked

    def __aiter__(self) -> AsyncIterator[str]:
        if self._deltas is None:
            self._deltas = self._recorded()
        return self._deltas

    @property
    def llm_name(self) -> str | None:
        return self._asked.llm_name

    @property
    def paid(self) -> bool:
        return self._asked is self._paid

    @property
    def oversized(self) -> bool:
        """Whether the final attempted answer exceeded the complete-answer bound."""
        return self._bounded.attempt.oversized

    async def aclose(self) -> None:
        if self._deltas is not None:
            await self._deltas.aclose()

    async def record_quality(self, score: float) -> None:
        """Rate the pool call that answered, once; a stepped-up answer is not the
        pool's to be rated for."""
        if self._pool is not None and not self.paid:
            await self._pool.record_quality(score)

    async def _recorded(self) -> AsyncGenerator[str]:
        # Every nested generator is closed through ``aclosing``: an ``async for``
        # alone leaves the one it drives to the garbage collector, and the pool's
        # slot would then come back whenever that happened to run.
        started = time.monotonic()
        try:
            async with aclosing(self._answer()) as answer:
                async for delta in answer:
                    yield delta
        except BackendError as exc:
            # The only record of why an entry failed: the reason reaches the reader as
            # one status code, and the call's record keeps it until the language's next
            # call overwrites it. The trace id is the row this call has in the broker's
            # own journal.
            logger.warning(
                "no answer for %s after %.1f s from the %s model %s (trace %s): %s",
                self._request.language.code,
                time.monotonic() - started,
                "paid" if self.paid else "pool",
                self.llm_name or "unnamed",
                self._request.trace_id or "none",
                exc,
            )
            self._report(error=str(exc))
            raise
        self._report()

    def _report(self, error: str | None = None) -> None:
        if self._request.reported:
            self._record(
                CallRecord(
                    llm_name=self.llm_name,
                    paid=self.paid,
                    ok=error is None,
                    at=datetime.now(tz=UTC),
                    error=error,
                ),
            )

    async def _answer(self) -> AsyncGenerator[str]:
        if self._pool is None:
            async with aclosing(self._paid.deltas()) as paid:
                async for delta in paid:
                    yield delta
            return
        miss: BudgetMissError | None = None
        try:
            async with aclosing(self._pool.deltas()) as pool:
                async for delta in pool:
                    yield delta
        except BudgetMissError as exc:
            miss = exc
        if not await self._steps_up(self._pool, miss):
            return
        # Only a policy hand-over leaves a pool answer the reader could go back to.
        async with aclosing(self._paid_replacement(self._pool, restorable=miss is None)) as paid:
            async for delta in paid:
                yield delta

    async def _steps_up(self, pool: PoolStep, miss: BudgetMissError | None) -> bool:
        """Whether the paid model takes the request over from the pool."""
        if self._request.pool_only:
            if miss is not None:
                raise BackendError(str(miss)) from miss
            return False
        usable = miss is None and pool.attempt.readable()
        handed_over = (
            usable
            and self._request.hand_over is not None
            and self._request.hand_over(pool.attempt.text)
        )
        if usable and not handed_over:
            return False
        code = self._request.language.code
        refusal = self._paid_refusal()
        if miss is not None:
            # Nothing answered, so there is nothing on the page worth keeping and
            # nothing for the reader to decide about. This is the one automatic step-up.
            if refusal is not None:
                raise BackendError(f"{miss}; paid step unavailable: {refusal}") from miss
            logger.info("the paid model takes over for %s: %s", code, miss)
            return True
        if not usable:
            # The pool answered, and the payload is what failed. It is rated down, and
            # the analysis stands: it is worth reading even when the card behind it
            # failed, and buying a paid answer over it is the reader's call to make.
            await pool.record_quality(0.0)
            logger.info(
                "the pool answer from %s stands for %s — the payload cannot be read and"
                " the pool has no other answer; the card is left failed",
                pool.llm_name or "unnamed",
                code,
            )
            return False
        if refusal is not None:
            logger.warning(
                "the pool answer from %s stands for %s — it is a declared misspelling"
                " and the paid step is unavailable: %s",
                pool.llm_name or "unnamed",
                code,
                refusal,
            )
            return False
        logger.info(
            "the paid model takes over for %s: the pool answer from %s is a declared misspelling",
            code,
            pool.llm_name or "unnamed",
        )
        return True

    async def _paid_replacement(
        self,
        pool: PoolStep,
        *,
        restorable: bool,
    ) -> AsyncGenerator[str]:
        """The paid answer, reaching the page only once it is whole and readable.

        Nothing already written is cleared to make room for a step that has produced
        nothing yet. A paid step that fails, or that answers as unusably as the one it
        took over from, leaves the reader with the analysis they were already reading
        rather than an empty page — and an answer the caller could have used, handed
        over on policy alone, is not spent on a provider error the reader never caused.
        """
        delivered = bool(pool.attempt.text)
        restorable = restorable and delivered
        self._asked = self._bounded = self._paid
        try:
            async with aclosing(self._paid.deltas()) as stream:
                paid = [delta async for delta in stream]
        except BackendError:
            self._bounded = pool
            if not restorable:
                # Nothing usable to fall back on, so the entry fails — but it fails with
                # whatever the pool had written still in front of the reader.
                raise
            self._asked = pool
            return
        if restorable and not self._paid.attempt.readable():
            logger.info(
                "the paid answer from %s for %s is unusable too; the pool answer stands",
                self.llm_name or "unnamed",
                self._request.language.code,
            )
            self._asked = self._bounded = pool
            return
        # Whole, and the reader can use it: the page it replaces is dropped in the same
        # breath as it is written, so text from two models is never spliced.
        if delivered and self._request.on_reset is not None:
            await self._request.on_reset()
        for delta in paid:
            yield delta
