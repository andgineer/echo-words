"""What a raw submission becomes, and which resends of it were already taken."""

import asyncio
import time
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Literal
from uuid import UUID

from echo_words.history import Entry
from echo_words.i18n import DEFAULT_LOCALE, message
from echo_words.languages import Language
from echo_words.scripts import script_route
from echo_words.wording import (
    MAX_TEXT_LENGTH,
    normalize_submission,
    plain_text,
    plain_unit,
    sanitize_context,
    split_words,
    unit_context,
    validate_text,
    validate_word,
)

SUBMISSION_RECEIPT_TTL_SECONDS = 7 * 24 * 60 * 60
SUBMISSION_RECEIPT_LIMIT = 4096
ReverseReading = Literal["forced", "script"]
SubmissionFingerprint = tuple[
    str, str, bool, str, Literal["unit"] | None, ReverseReading | None, bool
]
Clock = Callable[[], float]
SubmissionReceipt = tuple[SubmissionFingerprint, str, float]


class SubmissionRefusedError(Exception):
    """The input cannot be asked about; the text is the hint the reader is shown."""


@dataclass(frozen=True)
class Submission:
    """What the pipeline is asked, once the raw input has been read."""

    language: Language
    word: str
    lookup_only: bool
    context: str
    intent: Literal["unit"] | None
    reverse: ReverseReading | None
    typed: bool
    shared_script: bool

    @property
    def offers_reverse(self) -> bool:
        # A chip is queued exactly as a typed word is, but its alphabet is never read,
        # so it is never shared.
        return self.reverse is None and self.shared_script and self.intent == "unit"

    @property
    def fingerprint(self) -> SubmissionFingerprint:
        return (
            self.language.code,
            self.word,
            self.lookup_only,
            self.context,
            self.intent,
            self.reverse,
            self.typed,
        )


def read_submission(  # noqa: PLR0913 - each part of the raw submission is named.
    text: str,
    language: Language,
    *,
    target_lang: str,
    lookup_only: bool = False,
    shape: Literal["unit"] | None = None,
    context: str = "",
    locale: str = DEFAULT_LOCALE,
) -> Submission:
    word, lookup_only, forced = normalize_submission(text, lookup_only)
    # A chip's label comes from the app's own answer, so only typed input is ever
    # read for its language.
    typed = shape is None
    intent = shape
    if intent == "unit":
        word = plain_unit(word)
        hint = validate_word(word, language, locale, comma_between_words=True)
    else:
        word = plain_text(word)
        hint = validate_text(word, language, locale)
        if len(split_words(word)) == 1:
            word = plain_unit(word)
            intent = "unit"
            hint = validate_word(word, language, locale)
    route = script_route(word, language, target_lang) if typed else None
    reverse: ReverseReading | None = "forced" if forced else "script" if route == "target" else None
    if reverse is not None:
        # Read as the target language, which the tab's own rules say nothing about.
        hint = _reverse_hint(word, locale)
    if hint:
        raise SubmissionRefusedError(hint)
    context = sanitize_context(context)
    if intent == "unit":
        context = unit_context(context, word, language)
    return Submission(
        language=language,
        word=word,
        lookup_only=lookup_only,
        context=context,
        intent=intent,
        reverse=reverse,
        typed=typed,
        shared_script=route == "shared",
    )


def _reverse_hint(word: str, locale: str) -> str | None:
    if not plain_unit(word):
        return message("word.empty", locale)
    if len(word) > MAX_TEXT_LENGTH:
        return message("text.too_long", locale, limit=MAX_TEXT_LENGTH)
    return None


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
