"""The dispatcher for ordinary lookups and explicit paid requests."""

import logging
from datetime import UTC, date, datetime
from functools import partial
from typing import TYPE_CHECKING, Literal, Protocol

from echo_words.broker import BackendError, detail_alias, paid_alias
from echo_words.completion import Completion
from echo_words.config import Settings
from echo_words.languages import Language
from echo_words.model_call import AnswerCheck, CallRecord, CallRequest, ResetHook
from echo_words.paid_step import PaidStep
from echo_words.pool_step import PoolStep

if TYPE_CHECKING:
    from llmbroker import AsyncBroker

logger = logging.getLogger(__name__)


def utc_today() -> date:
    return datetime.now(tz=UTC).date()


class PaidRefusedError(BackendError):
    """A local refusal before the provider is asked, even if another call spent the last slot."""

    def __init__(self, reason: Literal["unavailable", "cap"], detail: str) -> None:
        super().__init__(detail)
        self.reason = reason


def told_to_the_page(exc: BackendError) -> str:
    """The code of a refusal of our own, which the page words itself; a provider's error
    as it came."""
    return exc.reason if isinstance(exc, PaidRefusedError) else str(exc)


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
        return self._completion(request, pool=PoolStep(self.broker, self.settings, request))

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
        request = CallRequest(prompt, language, trace_id=trace_id, reported=reported)
        return self._completion(request, detail=detail)

    def _completion(
        self,
        request: CallRequest,
        *,
        pool: PoolStep | None = None,
        detail: bool = False,
    ) -> Completion:
        language = request.language
        paid = PaidStep(
            self.broker,
            self.alias_for(language, detail=detail),
            request,
            params=self.settings.detail_params if detail else None,
            spend=partial(self.spend_paid_call, language, detail=detail),
        )
        return Completion(
            request,
            pool=pool,
            paid=paid,
            paid_refusal=partial(self.paid_refusal, language, detail=detail),
            record=partial(self.record_call, language),
        )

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
            logger.debug("paid availability snapshot failed: %s", exc)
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

    def record_call(self, language: Language, record: CallRecord) -> None:
        self.last_calls[language.code] = record

    def _roll_over(self) -> None:
        today = utc_today()
        if today != self._day:
            self._day = today
            self._paid_calls = 0
