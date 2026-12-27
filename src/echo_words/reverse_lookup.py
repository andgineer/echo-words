"""The reverse lookup: target-language input asked for as source-language words."""

import logging
from collections.abc import Collection
from contextlib import aclosing

from echo_words.answer_parser import ReverseAnswer, parse_reverse
from echo_words.broker import BackendError
from echo_words.cascade import Cascade
from echo_words.completion import Completion
from echo_words.jobs import Job
from echo_words.prompt import build_reverse_prompt
from echo_words.wording import plain_unit

logger = logging.getLogger(__name__)


class ReverseLookup:
    """Asks the pool, and the paid model where the pool's answer cannot stand."""

    def __init__(
        self,
        cascade: Cascade | None,
        target_lang: str,
        pool_models: Collection[str],
    ) -> None:
        self._cascade = cascade
        self._target_lang = target_lang
        self._pool_models = frozenset(pool_models)

    async def answer(self, job: Job, *, bought: bool) -> ReverseAnswer | None:
        """The reverse lookup of what was typed, or None when no model gave a usable one.

        `bought` is set only where nothing is on the page for the reader to keep: there the
        paid model replaces a pool answer unasked, elsewhere such an answer counts as none.
        """
        if self._cascade is None:
            return None
        prompt = build_reverse_prompt(job.language, plain_unit(job.word), self._target_lang)
        try:
            answer, pool = await self._pool_answer(self._cascade, job, prompt, bought=bought)
        except BackendError:
            return None
        model = getattr(pool, "llm_name", None)
        main = not self._pool_models or model in self._pool_models
        # A silent pool was stepped up inside that call, and a lookup is bought once.
        if getattr(pool, "paid", False) or (answer is not None and main):
            return answer
        if not bought:
            if answer is not None:
                logger.info(
                    "the last-resort reverse lookup for %s is dropped:"
                    " the pool answer came from %s",
                    job.language.code,
                    model or "unnamed",
                )
            return None
        if self._cascade.paid_refusal(job.language) is not None:
            return answer
        paid = await self._paid_answer(self._cascade, job, prompt)
        if answer is not None and paid is not None:
            logger.info(
                "the paid model answers the reverse lookup for %s: the pool answer came from %s",
                job.language.code,
                model or "unnamed",
            )
        elif answer is not None:
            logger.info(
                "the pool answer from %s stands for the reverse lookup for %s:"
                " the paid model gave none",
                model or "unnamed",
                job.language.code,
            )
        # A set-aside pool answer is still better than an entry that failed.
        return answer if paid is None else paid

    async def _pool_answer(
        self,
        cascade: Cascade,
        job: Job,
        prompt: str,
        *,
        bought: bool,
    ) -> tuple[ReverseAnswer | None, Completion]:
        parts: list[str] = []

        async def reset() -> None:
            parts.clear()

        def read(answer: str) -> ReverseAnswer | None:
            return parse_reverse(answer, job.language, self._target_lang)

        pool = cascade.stream_completion(
            prompt,
            job.language,
            trace_id=f"{job.entry_id}-reverse",
            on_reset=reset,
            usable=lambda answer: read(answer) is not None,
            # A silent pool steps a call up to the paid model by itself, and a lookup
            # that fails beside an answer in hand is not the language's last call.
            pool_only=not bought,
            reported=bought,
        )
        async with aclosing(pool):
            async for delta in pool:
                parts.append(delta)
        answer = read("".join(parts))
        await pool.record_quality(1.0 if answer is not None else 0.0)
        return answer, pool

    async def _paid_answer(self, cascade: Cascade, job: Job, prompt: str) -> ReverseAnswer | None:
        parts: list[str] = []
        try:
            paid = cascade.stream_paid(
                prompt,
                job.language,
                trace_id=f"{job.entry_id}-reverse-paid",
            )
            async with aclosing(paid):
                async for delta in paid:
                    parts.append(delta)
        except BackendError:
            return None
        return parse_reverse("".join(parts), job.language, self._target_lang)
