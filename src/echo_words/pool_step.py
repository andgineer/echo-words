"""The free pool's step of one answer: its stream, what replaces it, and its rating."""

import logging
from collections.abc import AsyncGenerator, AsyncIterator
from contextlib import aclosing, asynccontextmanager
from typing import TYPE_CHECKING

from echo_words.broker import BackendError, llmbroker
from echo_words.config import Settings
from echo_words.llm_backend import (
    STREAM_POOL_ANSWERS,
    PoolReplacementError,
    PoolStream,
    ask_pool,
    open_pool_stream,
)
from echo_words.model_call import Attempt, CallRequest

if TYPE_CHECKING:
    from llmbroker import AsyncBroker, AsyncResult

logger = logging.getLogger(__name__)


class PoolStep:
    def __init__(self, broker: "AsyncBroker", settings: Settings, request: CallRequest) -> None:
        self._broker = broker
        self._settings = settings
        self._request = request
        self._call: AsyncResult | PoolStream | None = None
        self._answered = False
        self._rated = False
        self.attempt = Attempt(request.usable)
        self.llm_name: str | None = None

    async def deltas(self) -> AsyncGenerator[str]:
        """Every answer the pool gives this request: the streamed one, the whole answer
        that voids it where another lane wins the race, and each further answer the same
        call can supply while the caller cannot read the one it has. ``attempt`` ends
        as the one the reader is left with."""
        # The stream is held open across the verdict, because the answers this call can
        # still supply exist only while it does, and the caller judges the whole answer
        # — which is after the last delta. Leaving its context is what gives the lanes
        # back to the pool.
        async with self._open() as stream:
            try:
                async with aclosing(self.attempt.bounded(self._first(stream))) as first:
                    async for delta in first:
                        yield delta
            except PoolReplacementError as replaced:
                logger.info(
                    "the pool stream from %s was replaced by a complete answer from %s",
                    replaced.streamed_llm_name,
                    replaced.result.llm_name,
                )
                async with aclosing(self._instead(replaced.result)) as won:
                    async for delta in won:
                        yield delta
            while stream is not None and not self.attempt.readable():
                answer = await self._next(stream)
                if answer is None:
                    return
                logger.info(
                    "the pool answer from %s is unusable for %s; %s answers the same call instead",
                    self.llm_name or "unnamed",
                    self._request.language.code,
                    answer.llm_name,
                )
                async with aclosing(self._instead(answer)) as other:
                    async for delta in other:
                        yield delta

    async def record_quality(self, score: float) -> None:
        """Rate the call that answered, once; an abandoned stream is not rated, and a
        rating this step already gave stands."""
        if self._rated or self._call is None or not self._answered:
            return
        self._rated = True
        errors = llmbroker()
        try:
            await self._call.record_quality(score)
        except ValueError:
            # An answer rated before it ended is this app's defect, not the journal's.
            raise
        except errors.UnknownCallError as exc:
            logger.info(
                "the answer from %s for %s stands unrated (trace %s): %s",
                self.llm_name or "unnamed",
                self._request.language.code,
                self._request.trace_id or "none",
                exc,
            )
        except Exception:
            logger.exception(
                "rating the answer from %s for %s failed (trace %s); the answer stands",
                self.llm_name or "unnamed",
                self._request.language.code,
                self._request.trace_id or "none",
            )

    @asynccontextmanager
    async def _open(self) -> AsyncIterator[PoolStream | None]:
        """The streamed pool call for this answer, or nothing on the whole-answer
        adapter, which has no call to come back to."""
        if not STREAM_POOL_ANSWERS:
            yield None
            return
        stream = open_pool_stream(
            self._broker,
            self._request.prompt,
            self._request.language,
            self._settings,
            trace_id=self._request.trace_id,
        )
        self._call = stream
        async with stream:
            yield stream

    async def _first(self, stream: PoolStream | None) -> AsyncGenerator[str]:
        if stream is not None:
            async for delta in stream:
                self.llm_name = stream.llm_name
                yield delta
            self._answered = True
            return
        whole = await ask_pool(
            self._broker,
            self._request.prompt,
            self._request.language,
            self._settings,
            trace_id=self._request.trace_id,
        )
        self._call = whole
        self.llm_name = whole.llm_name
        yield whole.text
        self._answered = True

    async def _next(self, stream: PoolStream) -> "AsyncResult | None":
        """The pool's next complete answer for this same call, or ``None`` when it has
        none left. A payload the caller cannot read is a poor reason to buy a paid
        answer while the models this call already raced are holding one."""
        # Rated where it is abandoned, so the router learns which model wrote what the
        # caller could not read; the rating at the end of the stream belongs to whatever
        # answer the caller is left with.
        await self.record_quality(0.0)
        try:
            return await stream.another()
        except BackendError as exc:
            # Nothing has failed for the reader: the answer in hand is still there and
            # the paid step is still ahead of it.
            logger.info(
                "the pool has no other answer for %s: %s",
                self._request.language.code,
                exc,
            )
            return None

    async def _instead(self, answer: "AsyncResult") -> AsyncGenerator[str]:
        """One whole answer in place of the text delivered so far, which it voids."""
        # Provisional text is dropped from the page rather than spliced with the answer
        # that takes its place, exactly as the paid step drops the answer it replaces.
        if self.attempt.text and self._request.on_reset is not None:
            await self._request.on_reset()
        # The bound and the rating belong to the answer the reader ends up with, not to
        # the discarded one.
        self.attempt = Attempt(self._request.usable)
        self._rated = False
        self._call = answer
        self.llm_name = answer.llm_name
        async with aclosing(self.attempt.bounded(_whole(answer.text))) as deltas:
            async for delta in deltas:
                yield delta
        self._answered = True


async def _whole(text: str) -> AsyncGenerator[str]:
    yield text
