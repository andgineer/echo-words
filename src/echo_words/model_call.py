"""What one model call is asked for, and the record of how it ended."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime

from echo_words.languages import Language

ResetHook = Callable[[], Awaitable[None]]
AnswerCheck = Callable[[str], bool]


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
    # Articles and follow-ups share a paid model and parameters across languages.
    detail: bool = False


@dataclass(frozen=True)
class CallRecord:
    """What answered, how it ended and when — the memory `/api/status` reads."""

    llm_name: str | None
    paid: bool
    ok: bool
    at: datetime
    error: str | None = None
