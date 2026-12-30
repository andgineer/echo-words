"""The single FIFO worker for submissions and every entry control."""

import asyncio
import logging
import time
import uuid
from collections.abc import Collection, Mapping
from contextlib import suppress
from functools import partial
from pathlib import Path
from typing import Literal

from echo_words.anki_store import CardStore
from echo_words.answering import Answering, ChoiceLookup, Clock
from echo_words.card_controls import CardControls
from echo_words.cascade import Cascade, PaidRefusedError
from echo_words.detail import DeeperArticle
from echo_words.events import EventHub
from echo_words.history import Answer, Entry, History
from echo_words.jobs import ControlState, DetailJob, Job, JobKind, QueueJob, RequestExpiredError
from echo_words.language_route import LanguageRouter, Tabs
from echo_words.languages import Language
from echo_words.lexicon import DictionaryLookup, Usage, UsageLookup, absent_from_references
from echo_words.recordings import AudioFetcher, Recordings
from echo_words.reverse_lookup import ReverseLookup
from echo_words.segments import Segment

logger = logging.getLogger(__name__)


async def _no_audio(_word: str, _language: Language) -> Path | None:
    return None


def _no_tabs() -> Mapping[str, Language]:
    return {}


async def _no_lookup(_word: str, _language: Language) -> bool | None:
    """No dictionary configured, which says nothing about any word."""
    return None


async def _no_usage(_word: str, _language: Language) -> Usage | None:
    """No encyclopedia configured, which says nothing about any word."""
    return None


class WordPipeline:
    """Register immediately, then process all entry work through one FIFO worker."""

    def __init__(  # noqa: PLR0913 - dependencies and bounded knobs are explicit.
        self,
        cascade: Cascade | None,
        *,
        target_lang: str,
        languages: Tabs = _no_tabs,
        events: EventHub | None = None,
        anki: CardStore | None = None,
        audio: AudioFetcher = _no_audio,
        dictionary: DictionaryLookup = _no_lookup,
        usage: UsageLookup = _no_usage,
        choices: ChoiceLookup | None = None,
        audio_timeout: float = 10,
        history_size: int = 50,
        clock: Clock = time.monotonic,
        reverse_pool_models: Collection[str] = (),
    ) -> None:
        self.cascade = cascade
        self.events = events or EventHub()
        self._queue: asyncio.Queue[QueueJob] = asyncio.Queue()
        self.history = History(history_size)
        self._entries = self.history.entries
        self._order = self.history.order
        self._revisions: dict[str, int] = {}
        self._control_states: dict[str, ControlState] = {}
        self._worker: asyncio.Task[None] | None = None
        self._answering = Answering(
            cascade,
            target_lang=target_lang,
            events=self.events,
            history=self.history,
            control_states=self._control_states,
            anki=anki,
            record=partial(Recordings, audio, audio_timeout),
            absent_from_references=partial(
                absent_from_references,
                dictionary=dictionary,
                usage=usage,
            ),
            choices=choices,
            router=LanguageRouter(
                ReverseLookup(cascade, target_lang, reverse_pool_models),
                target_lang=target_lang,
                languages=languages,
                events=self.events,
                is_current=self._is_current,
            ),
            is_current=self._is_current,
            paid_refusal=self._paid_refusal,
            clock=clock,
        )
        self.detail = DeeperArticle(
            cascade,
            target_lang=target_lang,
            events=self.events,
            entries=self._entries,
            active_control=self._active_control,
            register=self._register,
            paid_refusal=self._paid_refusal,
            enqueue=self._put,
        )
        self.controls = CardControls(
            anki=anki,
            events=self.events,
            active_control=self._active_control,
            paid_refusal=self._paid_refusal,
            enqueue=self.enqueue,
        )

    def start(self) -> None:
        if self._worker is None:
            self._worker = asyncio.create_task(self._work(), name="echo-words-pipeline")

    async def close(self) -> None:
        if self._worker is None:
            return
        self._worker.cancel()
        with suppress(asyncio.CancelledError):
            await self._worker
        self._worker = None

    async def join(self) -> None:
        await self._queue.join()

    async def enqueue(  # noqa: PLR0913 - public queue API carries the complete job.
        self,
        language: Language,
        word: str,
        lookup_only: bool,
        *,
        intent: Literal["unit"] | None = None,
        context: str = "",
        entry_id: str | None = None,
        request_id: uuid.UUID | None = None,
        reuse_entry: str | None = None,
        kind: JobKind = "submit",
        paid_only: bool = False,
        kept_audio: Path | None = None,
        kept_card_audio: Path | None = None,
        carded_word: str | None = None,
        kept_context_audio: Path | None = None,
        reverse: Literal["forced", "script"] | None = None,
        typed: bool = False,
        shared_script: bool = False,
        offers_reverse: bool = False,
        equivalents: tuple[Segment, ...] = (),
    ) -> Entry:
        if reuse_entry is not None:
            # A rebuild waits for the paid model's availability, and the entry may leave
            # the history meanwhile.
            if reuse_entry not in self._entries:
                raise RequestExpiredError
            entry = self._entries[reuse_entry]
            revision = self._revisions[reuse_entry] + 1
            self._revisions[reuse_entry] = revision
            if kind == "switch":
                self.detail.supersede(reuse_entry)
            # A paid rebuild stays completely unchanged until its queued call has
            # actually been admitted. Another paid job can spend the last daily
            # slot while this one waits, and a refusal must not blank the entry.
            if kind != "rebuild":
                entry.word = word
                entry.answer = Answer()
                await self.events.publish("reset", entry.answer_event())
        else:
            entry = Entry(
                entry_id=entry_id or uuid.uuid4().hex,
                word=word,
                lang=language.code,
                language=language.name,
                lookup_only=lookup_only,
                context=context,
            )
            self._register(entry)
            revision = 0
        self._put(
            Job(
                entry.entry_id,
                revision,
                language,
                word,
                lookup_only,
                context,
                intent,
                kind,
                paid_only,
                kept_audio,
                kept_card_audio,
                carded_word,
                kept_context_audio,
                reverse=reverse,
                typed=typed,
                shared_script=shared_script,
                offers_reverse=offers_reverse,
                equivalents=equivalents,
            ),
        )
        accepted = entry.public()
        # A retry after a lost POST receipt still has to behave like a tap.
        # Typed single words also have unit intent, but must remain typed.
        if kind == "submit" and not typed and intent == "unit":
            accepted["requested_shape"] = intent
        if request_id is not None:
            accepted["request_id"] = str(request_id)
        await self.events.publish("accepted", accepted)
        return entry

    def _register(self, entry: Entry) -> None:
        self.history.add(entry)
        self._revisions[entry.entry_id] = 0
        self._drop_evicted_state()

    def _put(self, job: QueueJob) -> None:
        self.history.begin_work(job.entry_id)
        self._queue.put_nowait(job)

    def recent(self, limit: int = 20) -> list[dict[str, object]]:
        # A running paid call is the pipeline's state, not the page's: without it here a
        # reload, or a trip to another screen, would drop the strip and the live dot
        # from a call that is still going.
        return [
            self.public_entry(self._entries[key]) for key in list(reversed(self._order))[:limit]
        ]

    def public_entry(self, entry: Entry) -> dict[str, object]:
        return {**entry.public(), "detail_pending": entry.entry_id in self.detail.pending}

    def counters(self, lang: str) -> dict[str, int]:
        return self.history.counts(lang)

    async def _work(self) -> None:
        while True:
            job = await self._queue.get()
            try:
                if isinstance(job, DetailJob):
                    await self.detail.run(job)
                else:
                    await self._answering.run(job)
            except Exception:  # noqa: BLE001
                logger.exception("word processing failed unexpectedly")
                if not isinstance(job, DetailJob):
                    await self._answering.fail(job)
            finally:
                self.history.end_work(job.entry_id)
                self._drop_evicted_state()
                self._queue.task_done()

    def _active_control(self, entry_id: str) -> tuple[Entry, ControlState]:
        entry = self._entries.get(entry_id)
        state = self._control_states.get(entry_id)
        if entry is None or state is None or entry.answer.action == "pending":
            raise RequestExpiredError
        return entry, state

    async def _paid_refusal(
        self,
        language: Language,
        *,
        detail: bool = False,
    ) -> PaidRefusedError | None:
        if self.cascade is None:
            return PaidRefusedError("unavailable", "no paid model is configured")
        return await self.cascade.refresh_paid_availability(language, detail=detail)

    def _drop_evicted_state(self) -> None:
        live = set(self._entries)
        for entry_id in set(self._revisions) - live:
            self._revisions.pop(entry_id, None)
            self._control_states.pop(entry_id, None)
            self.detail.forget(entry_id)

    def _is_current(self, job: Job) -> bool:
        return self._revisions.get(job.entry_id) == job.revision
