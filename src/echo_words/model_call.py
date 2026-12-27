"""One call to a model as the cascade's steps share it: what is asked, one attempt at
answering, and the record of how it ended."""

import logging
from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import aclosing
from dataclasses import dataclass
from datetime import datetime

from echo_words.answer_parser import MAX_COMPLETE_ANSWER_CHARS
from echo_words.languages import Language

ResetHook = Callable[[], Awaitable[None]]
AnswerCheck = Callable[[str], bool]

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class CallRequest:
    """What one answer is asked for: the prompt, its language and the entry it belongs to."""

    prompt: str
    language: Language
    trace_id: str | None = None
    on_reset: ResetHook | None = None
    usable: AnswerCheck | None = None
    hand_over: AnswerCheck | None = None
    # Whether this call may reach the paid model at all. A judgement asked beside the
    # answer is a pool question by design: paying for one would spend the day's cap on
    # every ordinary word, and the paid models are no better at it.
    pool_only: bool = False
    # Whether `/api/status` reports this call as the language's last one. A judgement
    # asked beside the answer is not the answer, and settles after it as often as not.
    reported: bool = True


@dataclass(frozen=True)
class CallRecord:
    """What answered, how it ended and when — the memory `/api/status` reads."""

    llm_name: str | None
    paid: bool
    ok: bool
    at: datetime
    error: str | None = None


class Attempt:
    """One model's text, kept within the complete-answer bound, and whether the caller
    can read it."""

    def __init__(self, usable: AnswerCheck | None) -> None:
        self._usable = usable
        self._kept: list[str] = []
        self.oversized = False

    @property
    def text(self) -> str:
        return "".join(self._kept)

    def readable(self) -> bool:
        return not self.oversized and (self._usable is None or self._usable(self.text))

    async def bounded(self, stream: AsyncGenerator[str]) -> AsyncGenerator[str]:
        remaining = MAX_COMPLETE_ANSWER_CHARS
        async with aclosing(stream) as deltas:
            async for delta in deltas:
                if self.oversized:
                    # Drain to settlement without retaining or exposing more output.
                    # A settled pool call can then receive the required quality score.
                    continue
                bounded = delta[:remaining]
                if bounded:
                    self._kept.append(bounded)
                    yield bounded
                    remaining -= len(bounded)
                if len(bounded) != len(delta):
                    self.oversized = True
                    logger.warning(
                        "LLM answer exceeded the %s-character complete-answer bound",
                        MAX_COMPLETE_ANSWER_CHARS,
                    )
