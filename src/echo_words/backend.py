"""The dispatcher for ordinary lookups and explicit paid requests."""

import logging
import time
from collections.abc import AsyncGenerator, AsyncIterator, Awaitable, Callable
from contextlib import aclosing, asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import TYPE_CHECKING, Literal, Protocol

from echo_words.answer_parser import MAX_COMPLETE_ANSWER_CHARS
from echo_words.api_backend import stream_api
from echo_words.broker import (
    BackendError,
    BudgetMissError,
    detail_alias,
    llmbroker,
    paid_alias,
)
from echo_words.config import Settings
from echo_words.languages import Language
from echo_words.llm_backend import (
    STREAM_POOL_ANSWERS,
    PoolReplacementError,
    PoolStream,
    ask_pool,
    open_pool_stream,
)

if TYPE_CHECKING:
    from llmbroker import AsyncBroker, AsyncResult

ResetHook = Callable[[], Awaitable[None]]
AnswerCheck = Callable[[str], bool]

logger = logging.getLogger(__name__)


def utc_today() -> date:
    return datetime.now(tz=UTC).date()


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


class PaidRefusedError(BackendError):
    """A local refusal before the provider is asked, even if another call spent the last slot."""

    def __init__(self, reason: Literal["unavailable", "cap"], detail: str) -> None:
        super().__init__(detail)
        self.reason = reason


def told_to_the_page(exc: BackendError) -> str:
    """The code of a refusal of our own, which the page words itself; a provider's error
    as it came."""
    return exc.reason if isinstance(exc, PaidRefusedError) else str(exc)


class Completion:
    """One answer: the deltas, who produced them, and the rating hook for that call."""

    def __init__(
        self,
        cascade: "Cascade",
        request: CallRequest,
        *,
        paid_only: bool = False,
    ) -> None:
        self._cascade = cascade
        self._request = request
        self._paid_only = paid_only
        self._deltas: AsyncGenerator[str] | None = None
        self._pool: AsyncResult | PoolStream | None = None
        self._pool_answered = False
        self._rated = False
        self._oversized = False
        self._pool_answer_usable = False
        self.llm_name: str | None = None
        self.paid = paid_only

    def __aiter__(self) -> AsyncIterator[str]:
        if self._deltas is None:
            self._deltas = self._recorded()
        return self._deltas

    @property
    def oversized(self) -> bool:
        """Whether the final attempted answer exceeded the complete-answer bound."""
        return self._oversized

    async def aclose(self) -> None:
        if self._deltas is not None:
            await self._deltas.aclose()

    async def record_quality(self, score: float) -> None:
        """Rate the pool call that answered, once; an abandoned or stepped-up stream is
        not rated, and a rating the cascade already gave stands."""
        if self._rated or self._pool is None or not self._pool_answered:
            return
        self._rated = True
        errors = llmbroker()
        try:
            await self._pool.record_quality(score)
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
            # one status code, and ``record_call`` keeps it until the language's next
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
            if self._request.reported:
                self._cascade.record_call(
                    self._request.language,
                    self.llm_name,
                    paid=self.paid,
                    ok=False,
                    error=str(exc),
                )
            raise
        if self._request.reported:
            self._cascade.record_call(
                self._request.language,
                self.llm_name,
                paid=self.paid,
                ok=True,
            )

    async def _answer(self) -> AsyncIterator[str]:
        if self._paid_only:
            async with aclosing(self._paid_deltas()) as paid:
                async for delta in self._bounded_deltas(paid):
                    yield delta
            return
        delivered: list[str] = []
        miss: BudgetMissError | None = None
        try:
            async with aclosing(self._pool_answers(delivered)) as pool:
                async for delta in pool:
                    yield delta
        except BudgetMissError as exc:
            miss = exc
        if not await self._steps_up(miss, "".join(delivered)):
            return
        async for delta in self._paid_replacement(
            delivered,
            restorable=self._pool_answer_usable and bool(delivered),
        ):
            yield delta

    async def _pool_answers(self, delivered: list[str]) -> AsyncIterator[str]:
        """Every answer the pool gives this request: the streamed one, the whole answer
        that voids it where another lane wins the race, and each further answer the same
        call can supply while the caller cannot read the one it has. ``delivered`` ends
        holding the text the reader is left with."""
        # The stream is held open across the verdict, because the answers this call can
        # still supply exist only while it does, and the caller judges the whole answer
        # — which is after the last delta. Leaving its context is what gives the lanes
        # back to the pool.
        async with self._open_pool() as stream:
            try:
                async with aclosing(self._pool_deltas(stream)) as pool:
                    async for delta in self._bounded_deltas(pool):
                        delivered.append(delta)
                        yield delta
            except PoolReplacementError as replaced:
                whole = self._replacement_deltas(replaced, shown=bool(delivered))
                async with aclosing(self._instead(whole, delivered)) as won:
                    async for delta in won:
                        yield delta
            while stream is not None and self._unusable("".join(delivered)):
                answer = await self._next_pool_answer(stream)
                if answer is None:
                    return
                whole = self._recovered_deltas(answer, shown=bool(delivered))
                async with aclosing(self._instead(whole, delivered)) as other:
                    async for delta in other:
                        yield delta

    async def _instead(
        self,
        answer: AsyncIterator[str],
        delivered: list[str],
    ) -> AsyncIterator[str]:
        """One whole answer in place of the text delivered so far, which it voids."""
        delivered.clear()
        async with aclosing(answer) as whole:
            async for delta in self._bounded_deltas(whole):
                delivered.append(delta)
                yield delta

    async def _next_pool_answer(self, stream: PoolStream) -> "AsyncResult | None":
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

    async def _recovered_deltas(
        self,
        answer: "AsyncResult",
        *,
        shown: bool,
    ) -> AsyncIterator[str]:
        """The pool's next complete answer, in place of the one the caller rejected."""
        logger.info(
            "the pool answer from %s is unusable for %s; %s answers the same call instead",
            self.llm_name or "unnamed",
            self._request.language.code,
            answer.llm_name,
        )
        if shown and self._request.on_reset is not None:
            await self._request.on_reset()
        # Both belong to the answer the reader ends up with, never to the rejected one:
        # the bound, and the rating the caller gives when the stream ends.
        self._oversized = False
        self._rated = False
        self._pool = answer
        self.llm_name = answer.llm_name
        yield answer.text

    async def _replacement_deltas(
        self,
        replaced: PoolReplacementError,
        *,
        shown: bool,
    ) -> AsyncIterator[str]:
        """The complete answer that won a raced stream, in place of the deltas it voids."""
        logger.info(
            "the pool stream from %s was replaced by a complete answer from %s",
            replaced.streamed_llm_name,
            replaced.result.llm_name,
        )
        # Provisional text is dropped from the page rather than spliced with the answer
        # that beat it, exactly as the paid step drops the pool answer it replaces.
        if shown and self._request.on_reset is not None:
            await self._request.on_reset()
        # The bound belongs to the answer the reader ends up with, not to the discarded one.
        self._oversized = False
        self._pool = replaced.result
        self.llm_name = replaced.result.llm_name
        yield replaced.result.text
        self._pool_answered = True

    async def _paid_replacement(
        self,
        delivered: list[str],
        *,
        restorable: bool,
    ) -> AsyncIterator[str]:
        """The paid answer, reaching the page only once it is whole and readable.

        Nothing already written is cleared to make room for a step that has produced
        nothing yet. A paid step that fails, or that answers as unusably as the one it
        took over from, leaves the reader with the analysis they were already reading
        rather than an empty page — and an answer the caller could have used, handed
        over on policy alone, is not spent on a provider error the reader never caused.
        """
        pool_name, pool_oversized = self.llm_name, self._oversized
        # The bound belongs to the paid attempt while it is running, and goes back to
        # the answer being given back if it is.
        self._oversized = False
        paid: list[str] = []
        try:
            async with aclosing(self._paid_deltas()) as stream:
                async for delta in self._bounded_deltas(stream):
                    paid.append(delta)
        except BackendError:
            if not restorable:
                # Nothing usable to fall back on, so the entry fails — but it fails with
                # whatever the pool had written still in front of the reader.
                self._oversized = pool_oversized
                raise
            self._give_back(pool_name, pool_oversized)
            return
        if restorable and self._unusable("".join(paid)):
            logger.info(
                "the paid answer from %s for %s is unusable too; the pool answer stands",
                self.llm_name or "unnamed",
                self._request.language.code,
            )
            self._give_back(pool_name, pool_oversized)
            return
        # Whole, and the reader can use it: the page it replaces is dropped in the same
        # breath as it is written, so text from two models is never spliced.
        if delivered and self._request.on_reset is not None:
            await self._request.on_reset()
        for delta in paid:
            yield delta

    def _give_back(self, pool_name: str | None, oversized: bool) -> None:
        """Leave the reader with the pool answer the paid step did not replace.

        Nothing is put back on the page, because nothing was taken off it; only the
        identity and the rating of the answer they are looking at have to return.
        """
        # Rated afresh by the caller, because the answer it ends up with is this one
        # again; a pool answer already rated down never reaches here.
        self.paid, self.llm_name, self._rated = False, pool_name, False
        self._oversized = oversized

    async def _steps_up(self, miss: BudgetMissError | None, answer: str) -> bool:
        """Whether the paid model takes the request over from the pool."""
        if self._request.pool_only:
            if miss is not None:
                raise BackendError(str(miss)) from miss
            return False
        usable = miss is None and not self._unusable(answer)
        self._pool_answer_usable = usable
        handed_over = (
            usable and self._request.hand_over is not None and self._request.hand_over(answer)
        )
        if usable and not handed_over:
            return False
        code = self._request.language.code
        refusal = self._cascade.paid_refusal(self._request.language)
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
            await self.record_quality(0.0)
            logger.info(
                "the pool answer from %s stands for %s — the payload cannot be read and"
                " the pool has no other answer; the card is left failed",
                self.llm_name or "unnamed",
                code,
            )
            return False
        if refusal is not None:
            logger.warning(
                "the pool answer from %s stands for %s — it is a declared misspelling"
                " and the paid step is unavailable: %s",
                self.llm_name or "unnamed",
                code,
                refusal,
            )
            return False
        # The pool answered as asked and another model takes it from here, so this call
        # is settled unrated. The caller rates once, at the end of the stream, and that
        # rating belongs to the answer it ends up with — not to this one.
        self._rated = True
        logger.info(
            "the paid model takes over for %s: the pool answer from %s is a declared misspelling",
            code,
            self.llm_name or "unnamed",
        )
        return True

    def _unusable(self, answer: str) -> bool:
        """Whether the caller cannot read this answer: the one trigger for asking the
        pool again, and half of the step-up decision."""
        return self._oversized or (
            self._request.usable is not None and not self._request.usable(answer)
        )

    async def _bounded_deltas(self, stream: AsyncIterator[str]) -> AsyncIterator[str]:
        remaining = MAX_COMPLETE_ANSWER_CHARS
        async for delta in stream:
            if self._oversized:
                # Drain to settlement without retaining or exposing more output.
                # A settled pool call can then receive the required quality score.
                continue
            bounded = delta[:remaining]
            if bounded:
                yield bounded
                remaining -= len(bounded)
            if len(bounded) != len(delta):
                self._oversized = True
                logger.warning(
                    "LLM answer exceeded the %s-character complete-answer bound",
                    MAX_COMPLETE_ANSWER_CHARS,
                )

    @asynccontextmanager
    async def _open_pool(self) -> AsyncIterator[PoolStream | None]:
        """The streamed pool call for this answer, or nothing on the whole-answer
        adapter, which has no call to come back to."""
        if not STREAM_POOL_ANSWERS:
            yield None
            return
        stream = open_pool_stream(
            self._cascade.broker,
            self._request.prompt,
            self._request.language,
            self._cascade.settings,
            trace_id=self._request.trace_id,
        )
        self._pool = stream
        async with stream:
            yield stream

    async def _pool_deltas(self, stream: PoolStream | None) -> AsyncIterator[str]:
        if stream is not None:
            async for delta in stream:
                self.llm_name = stream.llm_name
                yield delta
            self._pool_answered = True
            return
        pool = await ask_pool(
            self._cascade.broker,
            self._request.prompt,
            self._request.language,
            self._cascade.settings,
            trace_id=self._request.trace_id,
        )
        self._pool = pool
        self.llm_name = pool.llm_name
        yield pool.text
        self._pool_answered = True

    async def _paid_deltas(self) -> AsyncIterator[str]:
        language = self._request.language
        detail = self._request.detail
        alias = self._cascade.alias_for(language, detail=detail)
        self.paid = True
        self.llm_name = alias
        paid_stream = stream_api(
            self._cascade.broker,
            alias,
            self._request.prompt,
            params=self._cascade.settings.detail_params if detail else None,
            on_resolved=lambda: self._cascade.spend_paid_call(language, detail=detail),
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
                alias,
                f"{first_token_at:.1f} s" if first_token_at is not None else "never",
                time.monotonic() - started,
            )


class PaidRefusal(Protocol):
    """Why a paid call would be refused just now, or ``None`` when it would not."""

    async def __call__(
        self,
        language: Language,
        *,
        detail: bool = False,
    ) -> PaidRefusedError | None: ...


class Cascade:
    """The single seam the pipeline calls, and the one wallet the paid step spends from."""

    def __init__(self, broker: "AsyncBroker", settings: Settings) -> None:
        self.broker = broker
        self.settings = settings
        self._paid_calls = 0
        self.last_calls: dict[str, CallRecord] = {}
        self._direct_refusals: dict[str, str] = {}
        self._day = utc_today()

    @property
    def calls_today(self) -> int:
        self._roll_over()
        return self._paid_calls

    def stream_completion(  # noqa: PLR0913 - one call, and every hook the caller sets on it.
        self,
        prompt: str,
        language: Language,
        *,
        trace_id: str | None = None,
        on_reset: ResetHook | None = None,
        usable: AnswerCheck | None = None,
        hand_over: AnswerCheck | None = None,
        pool_only: bool = False,
        reported: bool = True,
    ) -> Completion:
        request = CallRequest(
            prompt,
            language,
            trace_id=trace_id,
            on_reset=on_reset,
            usable=usable,
            hand_over=hand_over,
            pool_only=pool_only,
            reported=reported,
        )
        return Completion(self, request)

    def stream_paid(
        self,
        prompt: str,
        language: Language,
        *,
        trace_id: str | None = None,
        detail: bool = False,
        reported: bool = True,
    ) -> Completion:
        """The paid model asked for by name — detail, follow-up or card rebuild."""
        self._check_paid(language, detail=detail)
        request = CallRequest(prompt, language, trace_id=trace_id, detail=detail, reported=reported)
        return Completion(self, request, paid_only=True)

    def paid_alias(self, language: Language) -> str:
        return paid_alias(language, self.settings)

    def alias_for(self, language: Language, *, detail: bool = False) -> str:
        return detail_alias(self.settings) if detail else self.paid_alias(language)

    def paid_refusal(
        self,
        language: Language,
        *,
        detail: bool = False,
    ) -> PaidRefusedError | None:
        """Why the paid step cannot happen, or ``None`` when it can."""
        try:
            self._check_paid(language, detail=detail)
        except PaidRefusedError as exc:
            return exc
        return None

    def _check_paid(self, language: Language, *, detail: bool) -> None:
        alias = self.alias_for(language, detail=detail)
        if not alias:
            raise PaidRefusedError("unavailable", "no paid model is configured")
        if refusal := self._direct_refusals.get(alias):
            raise PaidRefusedError("unavailable", refusal)
        today = self.calls_today
        cap = self.settings.api_daily_cap
        if cap and today >= cap:
            raise PaidRefusedError("cap", f"the daily paid-call cap ({cap}) is spent")

    async def refresh_paid_availability(
        self,
        language: Language,
        *,
        detail: bool = False,
    ) -> PaidRefusedError | None:
        """Refresh local key diagnostics before accepting an explicit paid job."""
        try:
            snapshot = await self.broker.snapshot()
        except Exception as exc:  # noqa: BLE001 - the direct call is the final authority.
            # snapshot() is local, but a corrupt journal should not prevent a
            # direct client from reporting its own more precise error.
            logging.getLogger(__name__).debug("paid availability snapshot failed: %s", exc)
        else:
            self.note_snapshot(snapshot)
        return self.paid_refusal(language, detail=detail)

    def note_snapshot(self, snapshot: object) -> None:
        """Cache direct-key refusals from llmbroker's local snapshot."""
        refusals: dict[str, str] = {}
        for missing in getattr(snapshot, "direct_missing_keys", ()):
            key = getattr(missing, "api_key_ref", "")
            help_text = getattr(missing, "help", "")
            reason = f"the paid model is missing {key}" if key else "the paid model key is missing"
            if help_text:
                reason = f"{reason}: {help_text}"
            for alias in getattr(missing, "entry_names", ()):
                refusals[str(alias)] = reason
        self._direct_refusals = refusals

    def spend_paid_call(self, language: Language, *, detail: bool = False) -> None:
        self._check_paid(language, detail=detail)
        self._paid_calls += 1

    def record_call(
        self,
        language: Language,
        llm_name: str | None,
        *,
        paid: bool,
        ok: bool,
        error: str | None = None,
    ) -> None:
        self.last_calls[language.code] = CallRecord(
            llm_name=llm_name,
            paid=paid,
            ok=ok,
            at=datetime.now(tz=UTC),
            error=error,
        )

    def _roll_over(self) -> None:
        today = utc_today()
        if today != self._day:
            self._day = today
            self._paid_calls = 0
