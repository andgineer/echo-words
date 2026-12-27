"""The paid model's step of one answer: one direct call, and the time it took."""

import logging
import time
from collections.abc import AsyncGenerator, Callable, Mapping
from contextlib import aclosing
from typing import TYPE_CHECKING

from echo_words.api_backend import stream_api
from echo_words.model_call import Attempt, CallRequest

if TYPE_CHECKING:
    from llmbroker import AsyncBroker

logger = logging.getLogger(__name__)


class PaidStep:
    def __init__(
        self,
        broker: "AsyncBroker",
        alias: str,
        request: CallRequest,
        *,
        params: Mapping[str, object] | None,
        spend: Callable[[], None],
    ) -> None:
        self._broker = broker
        self._alias = alias
        self._request = request
        self._params = params
        self._spend = spend
        self.attempt = Attempt(request.usable)
        self.llm_name: str | None = None

    async def deltas(self) -> AsyncGenerator[str]:
        self.llm_name = self._alias
        async with aclosing(self.attempt.bounded(self._timed())) as deltas:
            async for delta in deltas:
                yield delta

    async def _timed(self) -> AsyncGenerator[str]:
        paid_stream = stream_api(
            self._broker,
            self._alias,
            self._request.prompt,
            params=self._params,
            on_resolved=self._spend,
        )
        started = time.monotonic()
        first_token_at: float | None = None
        try:
            async with aclosing(paid_stream) as paid:
                async for delta in paid:
                    if first_token_at is None:
                        first_token_at = time.monotonic() - started
                    yield delta
        finally:
            # The paid step is journalled nowhere — the direct client keeps no row — so
            # this line is the only measurement of it. Both halves are reported: a step
            # that never spoke and one cut off mid-answer fail the same way to a reader
            # and take different fixes, and the budget bounds silence, not the answer.
            logger.info(
                "the paid model %s: first token after %s, ended after %.1f s",
                self._alias,
                f"{first_token_at:.1f} s" if first_token_at is not None else "never",
                time.monotonic() - started,
            )
