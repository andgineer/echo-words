"""The single FIFO worker for submissions and every entry control."""

import asyncio
import logging
import time
import unicodedata
import uuid
from collections.abc import Callable, Collection, Coroutine, Mapping
from contextlib import aclosing, suppress
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Any, Literal, Protocol

from echo_words.anki import Added
from echo_words.backend import Cascade, Completion
from echo_words.broker import BackendError
from echo_words.card import (
    AnswerKind,
    Meaning,
    Note,
    ParsedAnswer,
    ParsedText,
    ParsedUnit,
    joined_translations,
    same_wording,
)
from echo_words.events import EventHub
from echo_words.history import Entry, History, UndoState
from echo_words.i18n import DEFAULT_LOCALE, message
from echo_words.languages import (
    MAX_CONTEXT_LENGTH,
    Language,
    plain_unit,
    split_words,
    unit_wording,
    validate_text,
    validate_word,
)
from echo_words.lexicon import Usage
from echo_words.prompt import (
    CARD_DELIMITER,
    ReverseAnswer,
    Verdict,
    build_attestation_prompt,
    build_deep_translation_prompt,
    build_extended_prompt,
    build_prompt,
    build_reverse_prompt,
    extract_answer,
    parse_attestation,
    parse_reverse,
    parse_submission_language,
)
from echo_words.sanitizer import sanitize_html
from echo_words.segments import Segment, display_text

UPDATE_INTERVAL_SECONDS = 0.5
# Codes, not sentences: the client owns every user-facing wording, so a
# stored entry re-renders in whatever interface language is picked later.
ANALYSIS_FAILED_CODE = "analysis_failed"
DETAIL_FAILED_CODE = "detail_failed"
ADDED_STATUS = "added"
LOOKUP_ONLY_STATUS = "lookup_only"
TEXT_STATUS = "text"
CARD_FAILED_STATUS = "failed"
UNATTESTED_STATUS = "unattested"
MISSPELLED_STATUS = "misspelled"
DELETED_STATUS = "deleted"
# Each is its own action too, so neither the counters nor undo take it for a stored card.
REVERSE_NOT_A_WORD_STATUS = "reverse_not_a_word"
FOREIGN_STATUS = "foreign"
# To the reader of a Serbian tab these are the same language, and a model names a word
# they all spell alike by any of them.
_READ_AS_TAB = {"hr": "sr", "bs": "sr", "sh": "sr"}
REQUEST_EXPIRED = "request expired"
# An entry this process knows only because the page asked for its deeper article.
RESTORED_ACTION = "restored"
MAX_POST_GENERATION_AUDIO_WAIT_SECONDS = 10
# How long the judgement may still take once the article is complete. It is one line
# and normally lands long before; past this the answer stands unjudged rather than the
# reader waiting on a call that is not coming back.
ATTESTATION_GRACE_SECONDS = 5
# How long the first characters wait on the judgement. It normally answers well inside
# this; past it the answer stays withheld anyway, so the wait only decides whether the
# reader sees the article as it streams or all at once when the judgement lands.
FIRST_PAINT_SECONDS = 2
# The judgement has not been read yet; distinct from "read, and it said nothing".
_PENDING = object()

logger = logging.getLogger(__name__)


class Clock(Protocol):
    def __call__(self) -> float: ...


class CardStore(Protocol):
    async def add_note(
        self,
        note: Note,
        deck: str,
        audio_path: Path | None = None,
    ) -> Added: ...

    async def remove_note(self, note_id: int, media_filename: str | None = None) -> None: ...

    async def replace_note(
        self,
        note_id: int,
        note: Note,
        deck: str,
        audio_path: Path | None = None,
        old_media_filename: str | None = None,
    ) -> Added: ...


AudioFetcher = Callable[[str, Language], Coroutine[Any, Any, Path | None]]
DictionaryLookup = Callable[[str, Language], Coroutine[Any, Any, bool | None]]
UsageLookup = Callable[[str, Language], Coroutine[Any, Any, Usage | None]]
JobKind = Literal["submit", "rebuild", "switch"]
Tabs = Callable[[], Mapping[str, Language]]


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


@dataclass(frozen=True)
class Job:
    entry_id: str
    revision: int
    language: Language
    word: str
    lookup_only: bool
    context: str
    intent: Literal["unit"] | None = None
    kind: JobKind = "submit"
    paid_only: bool = False
    kept_audio: Path | None = None
    kept_card_audio: Path | None = None
    carded_word: str | None = None
    kept_context_audio: Path | None = None
    replace_note_id: int | None = None
    replace_media: str | None = None
    replaced_audio: Path | None = None
    replaced_card_audio: Path | None = None
    # Read as the target language before anything else: asked for with `!`, or written
    # in an alphabet the tab's language does not write.
    reverse: Literal["forced", "script"] | None = None
    # Typed by the reader rather than taken from the app's own answer, so its answer
    # also names the language it is written in.
    typed: bool = False
    # The tab's language and the target write this input's alphabet alike, so only the
    # answer can say which of the two it is.
    shared_script: bool = False
    offers_reverse: bool = False
    # The other source-language words a reverse lookup found beside the one carded.
    equivalents: tuple[Segment, ...] = ()

    @property
    def asked(self) -> str:
        # A switch or a rebuild queues a stored spelling that may keep its `!`, while the
        # API sends every unit by its words; the model is asked the API's shape.
        return unit_wording(self.word) if self.intent == "unit" else self.word


@dataclass(frozen=True)
class DetailJob:
    entry_id: str
    revision: int
    language: Language
    word: str
    context: str
    shape: AnswerKind


@dataclass(frozen=True)
class DetailSubject:
    """What a deeper article asks about. The page keeps it with the entry, because a
    restart empties this process while the reader's history survives it."""

    language: Language
    word: str
    context: str
    shape: AnswerKind = "unit"


@dataclass
class ControlState:
    input_word: str
    suggestion: str | None
    language: Language
    lookup_only: bool
    shown_spelling: str
    context: str
    note_id: int | None = None
    media_filename: str | None = None
    audio_path: Path | None = None
    context_audio_path: Path | None = None
    card_audio_path: Path | None = None
    carded_word: str | None = None
    equivalents: tuple[Segment, ...] = ()


@dataclass(frozen=True)
class StoreResult:
    status: str
    action: str
    note_id: int | None = None
    media_filename: str | None = None
    error: str | None = None
    kinds: tuple[str, ...] = ()


@dataclass(frozen=True)
class _LineRoute:
    """Where the language an answer names sends typed input: on as another job, out as
    a language no tab teaches, or nowhere."""

    job: Job | None = None
    foreign: str | None = None
    # The reverse lookup was asked and found no target word, so it is not offered again.
    reverse_refused: bool = False


_STAYS = _LineRoute()

QueueJob = Job | DetailJob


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
        audio_timeout: float = 10,
        history_size: int = 50,
        clock: Clock = time.monotonic,
        reverse_pool_models: Collection[str] = (),
    ) -> None:
        self.cascade = cascade
        self.events = events or EventHub()
        self.anki = anki
        self.audio = audio
        self.dictionary = dictionary
        self.usage = usage
        self.audio_timeout = audio_timeout
        self.target_lang = target_lang
        self.reverse_pool_models = frozenset(reverse_pool_models)
        # Read on every use: the editor replaces the table while the app runs.
        self.languages = languages
        self._clock = clock
        self._queue: asyncio.Queue[QueueJob] = asyncio.Queue()
        self.history = History(history_size)
        self._entries = self.history.entries
        self._order = self.history.order
        self._revisions: dict[str, int] = {}
        self._detail_revisions: dict[str, int] = {}
        self._latest_submissions: dict[str, str] = {}
        self._controls: dict[str, ControlState] = {}
        self._details_pending: set[str] = set()
        self._restored_details: dict[str, DetailSubject] = {}
        self._worker: asyncio.Task[None] | None = None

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
        reuse_entry: str | None = None,
        kind: JobKind = "submit",
        paid_only: bool = False,
        kept_audio: Path | None = None,
        kept_card_audio: Path | None = None,
        carded_word: str | None = None,
        kept_context_audio: Path | None = None,
        replace_note_id: int | None = None,
        replace_media: str | None = None,
        replaced_audio: Path | None = None,
        replaced_card_audio: Path | None = None,
        reverse: Literal["forced", "script"] | None = None,
        typed: bool = False,
        shared_script: bool = False,
        offers_reverse: bool = False,
        equivalents: tuple[Segment, ...] = (),
    ) -> Entry:
        if reuse_entry is not None:
            entry = self._entries[reuse_entry]
            revision = self._revisions[reuse_entry] + 1
            self._revisions[reuse_entry] = revision
            if kind == "switch":
                self._detail_revisions[reuse_entry] += 1
            # A paid rebuild stays completely unchanged until its queued call has
            # actually been admitted. Another paid job can spend the last daily
            # slot while this one waits, and a refusal must not blank the entry.
            if kind != "rebuild":
                self._reset_reused_entry(entry, language, word, lookup_only, context, kind)
                await self.events.publish(
                    "reset",
                    {
                        "entry_id": entry.entry_id,
                        **({"detail_html": ""} if kind == "switch" else {}),
                    },
                )
        else:
            entry = Entry(
                entry_id=entry_id or uuid.uuid4().hex,
                word=word,
                lang=language.code,
                language=language.name,
                lookup_only=lookup_only,
                shape=None,
                context=context,
            )
            self.history.add(entry)
            revision = 0
            self._revisions[entry.entry_id] = revision
            self._detail_revisions[entry.entry_id] = 0
            if kind == "submit":
                # Undo always follows the latest send, not the latest job to
                # finish. Invalidate it before queueing so a pending duplicate,
                # lookup, or failure can never expose the previous card.
                self._latest_submissions[language.code] = entry.entry_id
                self.history.undo.pop(language.code, None)
            self._drop_evicted_state()
        await self._queue.put(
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
                replace_note_id,
                replace_media,
                replaced_audio,
                replaced_card_audio,
                reverse=reverse,
                typed=typed,
                shared_script=shared_script,
                offers_reverse=offers_reverse,
                equivalents=equivalents,
            ),
        )
        await self.events.publish("accepted", entry.public())
        return entry

    def recent(self, limit: int = 20) -> list[dict[str, object]]:
        # A running paid call is the pipeline's state, not the page's: without it here a
        # reload, or a trip to another screen, would drop the strip and the live dot
        # from a call that is still going.
        return [
            self.public_entry(self._entries[key]) for key in list(reversed(self._order))[:limit]
        ]

    def public_entry(self, entry: Entry) -> dict[str, object]:
        return {**entry.public(), "detail_pending": entry.entry_id in self._details_pending}

    def counters(self, lang: str) -> dict[str, int]:
        return self.history.counts(lang)

    async def request_rebuild(self, entry_id: str, *, locale: str = DEFAULT_LOCALE) -> Entry:
        """The paid model asked for the same word again — to rebuild a card that exists,
        or to make one where the pool's payload could not."""
        entry, state = self._active_control(entry_id)
        # An entry whose card failed has no shape and no note, and is exactly the case
        # this is for: the answer was refused a card, and the reader is buying another.
        failed = entry.card_status == CARD_FAILED_STATUS
        if not failed and entry.shape != "unit":
            raise BackendError(message("text.no_rebuild", locale))
        if not failed and (entry.action != "added" or state.note_id is None):
            raise BackendError(message("card.no_rebuild", locale))
        refusal = await self._paid_refusal_fresh(state.language)
        if refusal is not None:
            raise BackendError(refusal)
        return await self.enqueue(
            state.language,
            state.carded_word or state.shown_spelling,
            state.lookup_only,
            intent="unit",
            context=state.context,
            reuse_entry=entry.entry_id,
            kind="rebuild",
            paid_only=True,
            kept_audio=state.audio_path,
            kept_card_audio=state.card_audio_path,
            carded_word=state.carded_word,
            kept_context_audio=state.context_audio_path,
            replace_note_id=state.note_id,
            replace_media=state.media_filename,
            equivalents=state.equivalents,
        )

    async def request_switch(self, entry_id: str) -> Entry:
        entry, state = self._active_control(entry_id)
        if not state.suggestion:
            raise ValueError("no correction is available")
        reverting = state.shown_spelling.casefold() != state.input_word.casefold()
        target = state.input_word if reverting else state.suggestion
        return await self.enqueue(
            state.language,
            target,
            state.lookup_only,
            intent="unit",
            context=state.context,
            reuse_entry=entry.entry_id,
            kind="switch",
            replace_note_id=state.note_id,
            replace_media=state.media_filename,
            replaced_audio=state.audio_path,
            replaced_card_audio=state.card_audio_path,
            equivalents=state.equivalents,
        )

    async def request_detail(
        self,
        entry_id: str,
        *,
        locale: str = DEFAULT_LOCALE,
        restored: DetailSubject | None = None,
    ) -> dict[str, object]:
        entry, subject = self._detail_target(entry_id, restored, locale)
        if entry_id in self._details_pending:
            return {"entry_id": entry_id, "queued": True}
        if entry.detail_html:
            return {"entry_id": entry_id, "detail_html": entry.detail_html, "cached": True}
        revision = self._detail_revisions[entry_id]
        refusal = await self._paid_refusal_fresh(subject.language, detail=True)
        # Availability refresh yields, so another request may have queued or finished it.
        if self._detail_revisions.get(entry_id) != revision:
            raise KeyError(REQUEST_EXPIRED)
        if entry_id in self._details_pending:
            return {"entry_id": entry_id, "queued": True}
        if entry.detail_html:
            return {"entry_id": entry_id, "detail_html": entry.detail_html, "cached": True}
        if refusal is not None:
            raise BackendError(refusal)
        self._details_pending.add(entry_id)
        await self._queue.put(
            DetailJob(
                entry_id, revision, subject.language, subject.word, subject.context, subject.shape
            ),
        )
        return {"entry_id": entry_id, "queued": True}

    def _detail_target(
        self,
        entry_id: str,
        restored: DetailSubject | None,
        locale: str,
    ) -> tuple[Entry, DetailSubject]:
        # What this process holds wins, being what the card was made from; the page's
        # copy stands in only for an entry the process no longer has.
        if entry_id in self._restored_details:
            return self._entries[entry_id], self._restored_details[entry_id]
        if restored is not None and entry_id not in self._entries:
            return self._restore_for_detail(entry_id, restored), restored
        entry, state = self._active_control(entry_id)
        if entry.shape is None:
            raise BackendError(message("entry.no_detail", locale))
        word = entry.word if entry.shape == "text" else _detail_word(state)
        return entry, DetailSubject(state.language, word, state.context, entry.shape)

    def _restore_for_detail(self, entry_id: str, subject: DetailSubject) -> Entry:
        # It carries the article and nothing else: with no control state behind it,
        # every control that would touch the card still answers that it expired.
        entry = Entry(
            entry_id=entry_id,
            lang=subject.language.code,
            word=subject.word,
            action=RESTORED_ACTION,
            context=subject.context,
            language=subject.language.name,
            shape=subject.shape,
        )
        self.history.add(entry)
        self._revisions[entry_id] = 0
        self._detail_revisions[entry_id] = 0
        self._restored_details[entry_id] = subject
        self._drop_evicted_state()
        return entry

    async def delete_card(self, entry_id: str, *, locale: str = DEFAULT_LOCALE) -> str:
        """Remove this entry's own note from Anki, leaving its analysis on the screen."""
        entry, state = self._active_control(entry_id)
        note_id = state.note_id
        if note_id is None or self.anki is None:
            # Refused rather than passed over in silence: the note may have gone from
            # Anki itself, and a button that answers a confirmed deletion with nothing
            # leaves the reader unable to tell which.
            raise BackendError(message("card.no_delete", locale))
        # The collection answers for its own media. The app's cached recording is
        # addressed by its text and shared with every entry for that wording, so it is
        # not this note's to take: the word stays audible on the screen.
        await self.anki.remove_note(note_id, state.media_filename)
        word = state.carded_word or state.shown_spelling
        state.note_id = None
        state.media_filename = None
        undo = self.history.undo.get(state.language.code)
        if undo is not None and undo.note_id == note_id:
            self.history.undo.pop(state.language.code, None)
        entry.card_status = DELETED_STATUS
        entry.card_kinds = []
        entry.card_error = None
        entry.card_kept = False
        entry.no_card_audio = False
        await self.events.publish(
            "done",
            {
                "entry_id": entry.entry_id,
                "card_status": entry.card_status,
                "card_kinds": [],
                "card_error": None,
                "card_kept": False,
                "no_card_audio": False,
                "audio_url": entry.audio_url,
            },
        )
        return word

    async def undo(self, language: Language) -> str | None:
        state = self.history.undo.get(language.code)
        if state is None or state.action != "added" or state.note_id is None:
            return None
        if self.anki is None:
            return None
        await self.anki.remove_note(state.note_id, state.media_filename)
        self.history.undo.pop(language.code, None)
        for control in self._controls.values():
            if control.note_id == state.note_id:
                control.note_id = None
                control.media_filename = None
        return state.word

    async def _work(self) -> None:
        while True:
            job = await self._queue.get()
            try:
                if isinstance(job, DetailJob):
                    await self._process_detail(job)
                else:
                    await self.process_word(job)
            except Exception:  # noqa: BLE001
                logger.exception("word processing failed unexpectedly")
                if isinstance(job, DetailJob):
                    self._details_pending.discard(job.entry_id)
                else:
                    await self._fail(job)
            finally:
                self._queue.task_done()

    async def process_word(self, job: Job) -> None:
        """Run a job to its end, through every job it turns into on the way: a reverse
        lookup becomes the job for the word it found, and input in another of the
        reader's languages becomes that tab's job."""
        step: Job | None = job
        while step is not None and self._is_current(step):
            if step.reverse is not None:
                step = await self._reverse(step)
            else:
                step = await self._answer(step)

    async def _reverse(self, job: Job) -> Job | None:
        """Turn a submission read as the target language into its source-language job."""
        entry = self._entries[job.entry_id]
        answer = await self._reverse_answer(job, bought=True)
        if not self._is_current(job):
            return None
        if answer is None:
            await self._fail(job)
            return None
        if answer.verdict == "not_a_word":
            not_a_word = StoreResult(REVERSE_NOT_A_WORD_STATUS, REVERSE_NOT_A_WORD_STATUS)
            await self._finish_entry(entry, "", "", None, not_a_word)
            return None
        return await self._reversed(job, entry, answer)

    async def _reverse_answer(self, job: Job, *, bought: bool) -> ReverseAnswer | None:
        """The reverse lookup of what was typed, or None when no model gave a usable one.

        `bought` is set only where nothing is on the page for the reader to keep: there the
        paid model replaces a pool answer unasked, elsewhere such an answer counts as none.
        """
        if self.cascade is None:
            return None
        prompt = build_reverse_prompt(job.language, plain_unit(job.word), self.target_lang)
        try:
            answer, pool = await self._pool_reverse(self.cascade, job, prompt, bought=bought)
        except BackendError:
            return None
        model = getattr(pool, "llm_name", None)
        main = not self.reverse_pool_models or model in self.reverse_pool_models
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
        if self._paid_refusal(job.language) is not None:
            return answer
        paid = await self._paid_reverse(self.cascade, job, prompt)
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

    async def _pool_reverse(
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
            return parse_reverse(answer, job.language, self.target_lang)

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

    async def _paid_reverse(self, cascade: Cascade, job: Job, prompt: str) -> ReverseAnswer | None:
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
        return parse_reverse("".join(parts), job.language, self.target_lang)

    async def _reversed(self, job: Job, entry: Entry, answer: ReverseAnswer) -> Job:
        """The entry and its job as the source-language wording found for what was typed.

        From here the entry is the one a tap on a chip for that wording would have made,
        so everything later reads the wording found and the typed one is never spoken.
        """
        typed = plain_unit(job.word)
        if answer.verdict == "sentence":
            word, context, read_as = answer.translation, job.context, None
            others: tuple[Segment, ...] = ()
            single = len(split_words(word)) == 1
            word = plain_unit(word) if single else word
        else:
            first, *rest = answer.equivalents
            word, context, single = first.word, first.example, True
            others = tuple(
                Segment(label=other.word, reason="", context=other.example) for other in rest
            )
            read_as = answer.read_as if _reads_another_word(answer.read_as, typed) else None
        intent: Literal["unit"] | None = "unit" if single else None
        entry.word = entry.shown_spelling = word
        entry.typed_word = typed
        entry.read_as = read_as
        entry.context = context
        entry.text = ""
        await self.events.publish(
            "reset",
            {
                "entry_id": entry.entry_id,
                "word": word,
                "typed_word": typed,
                "read_as": read_as,
                "context": context,
                # What a retry sends from here on: the wording found, as the chip or
                # the text it now is, and no longer what was typed.
                "requested_shape": intent,
            },
        )
        return replace(
            job,
            word=word,
            context=context,
            intent=intent,
            reverse=None,
            typed=False,
            shared_script=False,
            offers_reverse=False,
            equivalents=others,
        )

    async def _line_route(
        self,
        job: Job,
        entry: Entry,
        raw: str,
        attestation: "_Attestation",
    ) -> _LineRoute:
        """Where the language the answer names sends what the reader typed."""
        if not job.typed:
            return _STAYS
        named = parse_submission_language(raw, job.language, self.target_lang)
        if named == "source":
            return _STAYS
        if named == "target":
            return await self._target_reading(job, entry, attestation)
        tabs = self.languages()
        tab = tabs.get(named) or tabs.get(_READ_AS_TAB.get(named, ""))
        if tab is None:
            return _LineRoute(foreign=named)
        if tab.code == job.language.code or _tab_refuses(job, tab):
            return _STAYS
        return _LineRoute(job=await self._moved(job, entry, tab))

    async def _target_reading(
        self,
        job: Job,
        entry: Entry,
        attestation: "_Attestation",
    ) -> _LineRoute:
        """The reverse lookup of input the answer names the target's, as the last resort.

        A wrong reverse throws away the word the reader wanted and a missed one costs
        them a tap, so the answer in hand stands unless the lookup finds a target word.
        """
        if not job.shared_script:
            return _STAYS
        # The line alone takes a rare word of the tab spelled like a common target word
        # for the target's, so a single word also needs the judgement to refuse it.
        if job.intent == "unit" and not _refuses(await attestation.result()):
            return _STAYS
        answer = await self._reverse_answer(job, bought=False)
        if answer is None or not self._is_current(job):
            return _STAYS
        if answer.verdict == "not_a_word":
            return _LineRoute(reverse_refused=True)
        return _LineRoute(job=await self._reversed(job, entry, answer))

    async def _moved(self, job: Job, entry: Entry, tab: Language) -> Job:
        """The same input as a submission to the tab whose language it is written in."""
        self._reset_reused_entry(entry, tab, job.word, job.lookup_only, job.context, job.kind)
        # Undo follows the latest send: a word typed on that tab while this one was still
        # being answered was sent after it, and keeps the tab's undo.
        if not self._sent_after(self._latest_submissions.get(tab.code), entry.entry_id):
            self._latest_submissions[tab.code] = entry.entry_id
            self.history.undo.pop(tab.code, None)
        await self.events.publish(
            "moved",
            {"entry_id": entry.entry_id, "lang": tab.code, "language": tab.name},
        )
        # Asked once: the tab it lands on answers by its own rules and is not read again.
        return replace(job, language=tab, typed=False, shared_script=False, offers_reverse=False)

    def _sent_after(self, other: str | None, entry_id: str) -> bool:
        if other not in self._entries or entry_id not in self._entries:
            return False
        return self._order.index(other) > self._order.index(entry_id)

    async def _answer(self, job: Job) -> Job | None:  # noqa: C901, PLR0911, PLR0912, PLR0915
        """Answer a submission in its tab's language, or hand back the job it turned into."""
        entry = self._entries[job.entry_id]
        audio_task = None
        context_audio_task = None
        if job.kind != "rebuild":
            audio_task = asyncio.create_task(
                self.audio(job.word, job.language),
                name=f"echo-words-audio-{job.entry_id}",
            )
        # The text a unit was taken from is voiced too: its card can only carry the unit.
        context = _voiced_context(job)
        if job.kind != "rebuild" and context:
            context_audio_task = asyncio.create_task(
                self.audio(context, job.language),
                name=f"echo-words-context-audio-{job.entry_id}",
            )
        raw = ""
        last_published = ""
        last_update_at: float | None = None
        entry_reset = job.kind != "rebuild"

        async def reset() -> None:
            nonlocal raw, last_published, last_update_at
            if not self._is_current(job):
                return
            raw = ""
            last_published = ""
            last_update_at = None
            entry.text = ""
            await self.events.publish("reset", {"entry_id": entry.entry_id})

        attestation = _Attestation(self._attestation_task(job))
        try:
            if self.cascade is None:
                await self._fail(job)
                return None
            prompt = build_prompt(
                job.language,
                job.asked,
                self.target_lang,
                context=job.context,
                unit_intent=job.intent == "unit",
                typed=job.typed,
            )
            parsed: ParsedAnswer | None = None

            def read_answer(answer: str) -> None:
                nonlocal parsed
                parsed = extract_answer(
                    answer,
                    job.asked,
                    job.language,
                    unit_intent=job.intent == "unit",
                    context=job.context,
                    target=self.target_lang,
                )

            def complete(answer: str) -> bool:
                """Whether the answer is one the caller can use."""
                read_answer(answer)
                return parsed is not None

            def hand_over(answer: str) -> bool:
                """Whether the paid model decides instead, over a usable pool answer.

                Only a declared misspelling: the paid models correct all six registered
                ones against the pool's four, while they withhold fewer coinages, so a
                refusal stays here rather than being overturned by a weaker judge.
                """
                read_answer(answer)
                return parsed is not None and _declares_a_typo(parsed)

            paint_waited = False
            try:
                if job.paid_only:
                    completion = self.cascade.stream_paid(
                        prompt,
                        job.language,
                        trace_id=job.entry_id,
                    )
                else:
                    completion = self.cascade.stream_completion(
                        prompt,
                        job.language,
                        trace_id=job.entry_id,
                        on_reset=reset,
                        usable=complete,
                        hand_over=hand_over,
                    )
                async with aclosing(completion):
                    async for delta in completion:
                        if not self._is_current(job):
                            return None
                        if not entry_reset:
                            self._reset_reused_entry(
                                entry,
                                job.language,
                                job.word,
                                job.lookup_only,
                                job.context,
                                job.kind,
                            )
                            await self.events.publish("reset", {"entry_id": entry.entry_id})
                            entry_reset = True
                        raw += delta
                        if attestation.pending:
                            # Waited for once, briefly, so the first characters are not
                            # held back until the article's next chunk happens to
                            # arrive; after that the judgement is read, never waited
                            # for, and it keeps the answer withheld until it lands.
                            if not paint_waited:
                                paint_waited = True
                                await attestation.lands_within(FIRST_PAINT_SECONDS)
                            attestation.poll()
                        # Nothing is shown until the wording has been vouched for, and
                        # an unfinished judgement has not vouched for anything.
                        # Streaming first and blanking afterwards is the reader having
                        # seen the fabrication.
                        withheld = attestation.pending or attestation.refuses
                        visible = "" if withheld else sanitize_html(visible_analysis(raw))
                        entry.text = visible
                        last_published, last_update_at = await self._publish_progress(
                            entry,
                            visible,
                            last_published,
                            last_update_at,
                        )
                    if getattr(completion, "oversized", False):
                        parsed = None
                        quality = 0.0
                    else:
                        quality = 1.0 if complete(raw) else 0.0
                    await completion.record_quality(quality)
            except BackendError as exc:
                if job.kind == "rebuild" and not entry_reset:
                    await self.events.publish(
                        "control_error",
                        {"entry_id": entry.entry_id, "message": str(exc)},
                    )
                    return None
                await self._handle_backend_error(job, entry, last_published)
                return None
            if not self._is_current(job):
                return None
            route = await self._line_route(job, entry, raw, attestation)
            if route.job is not None or not self._is_current(job):
                return route.job
            foreign = route.foreign is not None
            if foreign:
                # The reader is not learning this language: the answer stays as written,
                # and nothing of it is carded, spoken in the tab's voice or offered.
                parsed = None
                audio_path = context_audio_path = card_audio_path = None
            else:
                audio_path, context_audio_path, card_audio_path = await self._audio_paths(
                    job,
                    parsed,
                    audio_task,
                    context_audio_task,
                    context,
                )
                audio_task = None
                context_audio_task = None
            attested = await attestation.result()
            # A correction overrules the standalone refusal: nobody writes `recieve` —
            # being a misspelling is what that means (spec/decision-answer-shape.md).
            # What the note then carries is the correction, and the judgement never saw
            # it, so it is asked again about that wording. Without this a coinage the
            # judgement refused is carded whenever the answer "corrects" it into a
            # second invention, which is the one case where the refusal is discarded
            # and nothing takes its place.
            refused = _refuses(attested)
            if refused and _declares_a_typo(parsed):
                corrected = _corrected_headword(parsed, job)
                refused = corrected is not None and _refuses(
                    await self._attest(job, corrected, suffix="-correction"),
                )
            if foreign:
                # Ahead of the refusal: the judgement is about the tab's language, which
                # a word of another one is rightly not used in.
                stored = StoreResult(FOREIGN_STATUS, FOREIGN_STATUS)
            elif refused:
                # A refused lookup is still a lookup: it made no card either way.
                stored = StoreResult(
                    UNATTESTED_STATUS,
                    "lookup" if job.lookup_only else "unattested",
                )
            else:
                stored = await self._store_card(job, parsed, card_audio_path)
            if job.kind == "switch" and _kept_previous_note(job, stored):
                # The switch stored nothing, so the entry stays on the note it had and
                # keeps playing the recording of the spelling that note carries.
                audio_path = job.replaced_audio
            if stored.status == UNATTESTED_STATUS:
                # Speaking a string the answer would not vouch for tells the reader it
                # is a word, which is the claim the answer refused to make. Detaching is
                # all that is done here: a recording is addressed by its text, so the
                # same file may already be serving another live entry.
                audio_path = context_audio_path = card_audio_path = None
            # A corrected misspelling is not a word anyone says, so the player must
            # speak the headword the note was made about rather than teaching the
            # reader to pronounce the slip the answer just fixed.
            if (
                card_audio_path is not None
                and _declares_a_typo(parsed)
                and isinstance(parsed, ParsedUnit)
                and not _same_text(parsed.typed, parsed.note.word)
            ):
                audio_path = card_audio_path
            entry.audio_file = audio_path.name if audio_path else None
            entry.no_audio = audio_path is None and stored.status not in {
                UNATTESTED_STATUS,
                FOREIGN_STATUS,
            }
            entry.no_card_audio = stored.action == "added" and card_audio_path is None
            # A status that says nothing was carded must not stand over a surviving note.
            entry.card_kept = _kept_previous_note(job, stored)
            entry.analysed_as = _analysed_as(job, parsed)
            entry.analysed_as_card = (
                parsed.note.card_word
                if entry.analysed_as is not None and isinstance(parsed, ParsedUnit)
                else None
            )
            entry.typo_suspected = _declares_a_typo(parsed)
            entry.not_in_references, entry.usage_search_url = await self._absent_from_references(
                job,
                parsed,
            )
            withheld = stored.status == UNATTESTED_STATUS
            if withheld:
                # Everything read out of a withheld answer goes with it: a chip is the
                # same invention one tap away, and a detail is the article again.
                entry.text = raw = ""
                last_published = ""
                parsed = None
                entry.analysed_as, entry.analysed_as_card, entry.typo_suspected = None, None, False
            entry.context_audio_file = context_audio_path.name if context_audio_path else None
            suggestion = self._correction_target(job, parsed)
            chips, segment_kind = _segments_for(parsed, job)
            entry.segments = [asdict(segment) for segment in chips]
            entry.segment_kind = segment_kind
            entry.carded_sense = (
                parsed.note.sense
                if isinstance(parsed, ParsedUnit)
                and segment_kind == "senses"
                and stored.status == ADDED_STATUS
                else None
            )
            entry.shape = parsed.kind if parsed is not None else None
            entry.model = getattr(completion, "llm_name", None)
            paid_ready = (
                await self._paid_refusal_fresh(job.language, detail=entry.shape == "text") is None
            )
            entry.detail_available = entry.shape is not None and paid_ready
            # The payload failed where the article did not. The paid answer is offered
            # rather than taken, because the analysis in front of the reader is usually
            # a good one and only they can say it is worth replacing.
            entry.paid_answer_available = stored.status == CARD_FAILED_STATUS and paid_ready
            entry.foreign_language = route.foreign
            entry.reverse_offered = (
                job.offers_reverse
                and not route.reverse_refused
                and stored.status == UNATTESTED_STATUS
            )
            self._update_state(
                job,
                parsed,
                stored,
                audio_path,
                context_audio_path,
                card_audio_path,
            )
            if entry.shape == "unit":
                entry.detail_word = _detail_word(self._controls[job.entry_id])
            elif entry.shape == "text":
                entry.detail_word = entry.word
            await self._finish_entry(entry, raw, last_published, suggestion, stored)
        finally:
            for pending in (audio_task, context_audio_task):
                if pending is not None:
                    _cancel_task(pending)
            attestation.cancel()
        return None

    async def _absent_from_references(
        self,
        job: Job,
        parsed: ParsedAnswer | None,
    ) -> tuple[bool, str | None]:
        """Whether no reference work outside the models has the wording, and where the
        reader can see the search that came back empty.

        A dictionary alone accuses set expressions no wiki carries: over the registered
        fixtures the wikis lack `у реду`, `zur Verfügung stehen` and ten more, against
        four coinages they rightly lack. So a miss is only reported once the
        encyclopedia has also never written the wording, which every coinage measured
        satisfies and every real wording but a colloquial clause does not.

        Asked of the headword rather than the submission, because the headword is what
        the note teaches. Only a definite absence is reported: an unreachable service
        says nothing, and a text answer teaches no single wording.
        """
        if not isinstance(parsed, ParsedUnit):
            return False, None
        # Asked by its words alone: a dictionary titles a formula without the `!` its card keeps.
        wording = plain_unit(parsed.note.word)
        try:
            if await self.dictionary(wording, job.language) is not False:
                return False, None
            found = await self.usage(wording, job.language)
        except Exception:
            # The note is already saved: failing the entry here would invite a second one.
            logger.exception("reference lookup failed for %s/%r", job.language.code, wording)
            return False, None
        if found is None or found.hits:
            return False, None
        return True, found.search_url

    def _attestation_task(self, job: Job) -> "asyncio.Task[Verdict | None] | None":
        """Ask the pool in parallel whether the submitted wording is used at all.

        A judgement asked on its own withholds measurably more coinages than the same
        judgement asked at the head of the answer that has a dictionary entry to write.
        """
        # A rebuild is about a note the reader already has and already accepted;
        # re-deciding that here would delete it over an action they asked for.
        if self.cascade is None or job.intent != "unit" or job.paid_only or job.kind == "rebuild":
            return None
        return asyncio.create_task(
            self._attest(job, job.word),
            name=f"echo-words-attestation-{job.entry_id}",
        )

    async def _attest(self, job: Job, word: str, suffix: str = "") -> Verdict | None:
        if self.cascade is None:
            return None
        answer = ""
        try:
            completion = self.cascade.stream_completion(
                # A unit is judged by its words, and a corrected headword may keep its `!`.
                build_attestation_prompt(job.language, unit_wording(word)),
                job.language,
                trace_id=f"{job.entry_id}-attestation{suffix}",
                pool_only=True,
                reported=False,
            )
            async with aclosing(completion):
                async for delta in completion:
                    answer += delta
            verdict = parse_attestation(answer)
            await completion.record_quality(1.0 if verdict is not None else 0.0)
        except BackendError:
            # An attestation that never arrived is not an objection; refusing on the
            # pool's silence would withhold real words, which is the worse error.
            return None
        else:
            return verdict

    async def _process_detail(self, job: DetailJob) -> None:
        entry = self._entries.get(job.entry_id)
        if entry is None or self.cascade is None or not self._is_detail_current(job):
            self._details_pending.discard(job.entry_id)
            return
        raw = ""
        if job.shape == "text":
            prompt = build_deep_translation_prompt(job.language, job.word, self.target_lang)
        else:
            prompt = build_extended_prompt(
                job.language,
                job.word,
                self.target_lang,
                context=job.context,
            )
        try:
            completion = self.cascade.stream_paid(
                prompt,
                job.language,
                trace_id=f"{job.entry_id}-detail",
                detail=True,
            )
            async with aclosing(completion):
                async for delta in completion:
                    if not self._is_detail_current(job):
                        return
                    raw += delta
                    entry.detail_html = sanitize_html(visible_analysis(raw))
                    entry.detail_model = getattr(completion, "llm_name", None)
                    await self.events.publish(
                        "detail",
                        {
                            "entry_id": entry.entry_id,
                            "text": entry.detail_html,
                            "model": entry.detail_model,
                            "streaming": True,
                        },
                    )
            # The text arrives in pieces, so only this says the call is over: without it
            # the reader would lose the progress strip at the first piece of ten seconds.
            await self.events.publish(
                "detail",
                {
                    "entry_id": entry.entry_id,
                    "text": entry.detail_html,
                    "model": entry.detail_model,
                },
            )
        except BackendError as exc:
            if not self._is_detail_current(job):
                return
            entry.detail_html = ""
            entry.detail_model = None
            await self.events.publish(
                "detail",
                {"entry_id": entry.entry_id, "error": str(exc)},
            )
        except Exception:
            # Only an event ends the strip and the live dot, so a failure that is not the
            # backend's own has to send one too: the reader would otherwise sit in front
            # of a call that stopped running until the page is reloaded.
            if self._is_detail_current(job):
                entry.detail_html = ""
                entry.detail_model = None
                await self.events.publish(
                    "detail",
                    {"entry_id": entry.entry_id, "error": DETAIL_FAILED_CODE},
                )
            raise
        finally:
            self._details_pending.discard(job.entry_id)

    async def _audio_paths(  # noqa: C901, PLR0912 - three roles share one deadline.
        self,
        job: Job,
        parsed: ParsedAnswer | None,
        submitted_task: asyncio.Task[Path | None] | None,
        context_task: asyncio.Task[Path | None] | None,
        context: str,
    ) -> tuple[Path | None, Path | None, Path | None]:
        tasks: dict[asyncio.Task[Path | None], str] = {}
        if submitted_task is not None:
            tasks[submitted_task] = job.word
        if context_task is not None:
            tasks[context_task] = context

        card_task: asyncio.Task[Path | None] | None = None
        card_audio = None
        if not job.lookup_only and isinstance(parsed, ParsedUnit):
            headword = parsed.note.word
            if job.carded_word and _same_text(job.carded_word, headword):
                card_audio = job.kept_card_audio
            elif _same_text(job.word, headword):
                card_task = submitted_task
                if card_task is None:
                    card_audio = job.kept_audio
            else:
                card_task = asyncio.create_task(
                    self.audio(headword, job.language),
                    name=f"echo-words-card-audio-{job.entry_id}",
                )
                tasks[card_task] = headword

        pending: set[asyncio.Task[Path | None]] = set()
        try:
            if tasks:
                _done, pending = await asyncio.wait(
                    set(tasks),
                    timeout=min(self.audio_timeout, MAX_POST_GENERATION_AUDIO_WAIT_SECONDS),
                )
        except BaseException:
            for task in tasks:
                _cancel_task(task)
            raise
        for task in pending:
            logger.warning(
                "pronunciation timed out for %s/%r",
                job.language.code,
                tasks[task],
            )
            _cancel_task(task)

        submitted_audio = job.kept_audio
        if submitted_task is not None and submitted_task not in pending:
            submitted_audio = _audio_result(submitted_task, job.language, job.word)
        context_audio = job.kept_context_audio
        if context_task is not None and context_task not in pending:
            context_audio = _audio_result(context_task, job.language, context)
        # No task means card_audio is already the reused file chosen above; an
        # identity test alone would call that case a shared submitted-word task.
        if card_task is not None:
            if card_task is submitted_task:
                card_audio = submitted_audio
            elif card_task not in pending:
                card_audio = _audio_result(card_task, job.language, parsed.note.word)
        return submitted_audio, context_audio, card_audio

    async def _store_card(
        self,
        job: Job,
        parsed: ParsedAnswer | None,
        audio_path: Path | None,
    ) -> StoreResult:
        if isinstance(parsed, ParsedText) or job.lookup_only:
            # Action "lookup" keeps the existing counters and lets undo answer
            # "nothing to undo" with no branch of its own.
            status = TEXT_STATUS if isinstance(parsed, ParsedText) else LOOKUP_ONLY_STATUS
            return StoreResult(status, "lookup")
        if not isinstance(parsed, ParsedUnit) or self.anki is None:
            return StoreResult(CARD_FAILED_STATUS, "failed")
        if _kept_the_misspelling(job, parsed):
            # The answer called the submission misspelled and still headed itself with
            # it, so the only card it offers teaches the spelling it just called wrong.
            return StoreResult(MISSPELLED_STATUS, "misspelled")
        note = parsed.note
        try:
            if job.replace_note_id is not None:
                result = await self.anki.replace_note(
                    job.replace_note_id,
                    note,
                    job.language.deck,
                    audio_path,
                    job.replace_media,
                )
            else:
                result = await self.anki.add_note(note, job.language.deck, audio_path)
        except Exception as exc:  # noqa: BLE001
            logger.exception("could not add %r to Anki", job.word)
            return StoreResult(CARD_FAILED_STATUS, "failed", error=str(exc) or None)
        return StoreResult(
            ADDED_STATUS,
            "added",
            result.note_id,
            result.media_filename,
            kinds=result.kinds,
        )

    async def _finish_entry(  # noqa: PLR0913, PLR0917
        self,
        entry: Entry,
        raw: str,
        last_published: str,
        suggestion: str | None,
        stored: StoreResult,
    ) -> None:
        final = sanitize_html(visible_analysis(raw))
        entry.text = final
        if final != last_published:
            await self._publish_update(entry)
        entry.action = stored.action
        entry.card_status = stored.status
        entry.card_kinds = list(stored.kinds)
        entry.card_error = stored.error
        entry.suggestion = suggestion
        entry.shown_spelling = entry.word
        control = self._controls.get(entry.entry_id)
        # Which way the offer points: towards the suggestion, or back to what was
        # typed. Without it the entry would call the learner's own spelling the
        # usual one as soon as they switched away from it.
        entry.showing_other_spelling = bool(
            control
            and control.suggestion
            and control.shown_spelling.casefold() != control.input_word.casefold(),
        )
        await self.events.publish(
            "done",
            {
                "entry_id": entry.entry_id,
                "text": final,
                "suggestion": suggestion,
                "shown_spelling": entry.shown_spelling,
                "card_status": stored.status,
                "card_kinds": entry.card_kinds,
                "card_error": stored.error,
                "no_audio": entry.no_audio,
                "no_card_audio": entry.no_card_audio,
                "card_kept": entry.card_kept,
                "analysed_as": entry.analysed_as,
                "analysed_as_card": entry.analysed_as_card,
                "typo_suspected": entry.typo_suspected,
                "showing_other_spelling": entry.showing_other_spelling,
                "segments": entry.segments,
                "segment_kind": entry.segment_kind,
                "carded_sense": entry.carded_sense,
                "shape": entry.shape,
                "audio_url": entry.audio_url,
                "context_audio_url": entry.context_audio_url,
                "model": entry.model,
                "detail_available": entry.detail_available,
                "detail_word": entry.detail_word,
                "paid_answer_available": entry.paid_answer_available,
                "reverse_offered": entry.reverse_offered,
                "foreign_language": entry.foreign_language,
            },
        )
        self.history.trim()
        self._drop_evicted_state()

    def _update_state(  # noqa: PLR0913, PLR0917 - the complete result is explicit.
        self,
        job: Job,
        parsed: ParsedAnswer | None,
        stored: StoreResult,
        audio_path: Path | None,
        context_audio_path: Path | None,
        card_audio_path: Path | None,
    ) -> None:
        parsed_suggestion = _suggestion_from(parsed)
        existing = self._controls.get(job.entry_id)
        if existing is None:
            existing = ControlState(
                input_word=job.word,
                suggestion=parsed_suggestion,
                language=job.language,
                lookup_only=job.lookup_only,
                shown_spelling=job.word,
                context=job.context,
            )
            self._controls[job.entry_id] = existing
        elif job.kind == "submit":
            existing.input_word = job.word
            existing.suggestion = parsed_suggestion
        if job.kind != "rebuild":
            existing.shown_spelling = job.word
        existing.context_audio_path = context_audio_path
        existing.equivalents = job.equivalents
        replacement_failed = _kept_previous_note(job, stored)
        if not replacement_failed:
            existing.note_id = stored.note_id
            existing.media_filename = stored.media_filename
            existing.audio_path = audio_path
            existing.card_audio_path = card_audio_path
            existing.carded_word = parsed.note.word if isinstance(parsed, ParsedUnit) else None
        if job.kind == "submit":
            self.history.bump(job.language.code, stored.action)
            if self._latest_submissions.get(job.language.code) == job.entry_id:
                self.history.undo[job.language.code] = UndoState(
                    word=job.word,
                    action=stored.action,
                    note_id=stored.note_id,
                    media_filename=stored.media_filename,
                    audio_file=audio_path.name if audio_path else None,
                    card_audio_file=card_audio_path.name if card_audio_path else None,
                    lookup_only=job.lookup_only,
                )
        elif not replacement_failed:
            undo = self.history.undo.get(job.language.code)
            # A switch over an entry that never stored a note — a refusal, a card that
            # failed, a misspelling left uncarded — has nothing to replace, so it writes
            # the first undo state this entry ever had.
            cards_first = (
                job.replace_note_id is None
                and stored.note_id is not None
                and self._latest_submissions.get(job.language.code) == job.entry_id
            )
            replaces_undone_note = (
                job.replace_note_id is not None
                and undo is not None
                and undo.note_id == job.replace_note_id
            )
            if cards_first or replaces_undone_note:
                self.history.undo[job.language.code] = UndoState(
                    word=job.word,
                    action=stored.action,
                    note_id=stored.note_id,
                    media_filename=stored.media_filename,
                    audio_file=audio_path.name if audio_path else None,
                    card_audio_file=card_audio_path.name if card_audio_path else None,
                    lookup_only=job.lookup_only,
                )

    def _correction_target(self, job: Job, parsed: ParsedAnswer | None) -> str | None:
        if job.kind == "switch":
            state = self._controls.get(job.entry_id)
            if state is None or not state.suggestion:
                return None
            if job.word.casefold() == state.input_word.casefold():
                return state.suggestion
            return state.input_word
        if job.kind == "rebuild":
            state = self._controls.get(job.entry_id)
            if state is not None and state.suggestion:
                # A rebuild carries the carded headword, not the spelling on screen.
                return (
                    state.input_word
                    if state.shown_spelling.casefold() != state.input_word.casefold()
                    else state.suggestion
                )
        return _suggestion_from(parsed)

    async def _handle_backend_error(self, job: Job, entry: Entry, last_published: str) -> None:
        if not self._is_current(job):
            return
        if entry.text != last_published:
            await self._publish_update(entry)
        await self._fail(job)

    async def _publish_progress(
        self,
        entry: Entry,
        visible: str,
        last_published: str,
        last_update_at: float | None,
    ) -> tuple[str, float | None]:
        if visible == last_published:
            return last_published, last_update_at
        now = self._clock()
        if last_update_at is not None and now - last_update_at < UPDATE_INTERVAL_SECONDS:
            return last_published, last_update_at
        await self._publish_update(entry)
        return visible, now

    async def _publish_update(self, entry: Entry) -> None:
        await self.events.publish("update", {"entry_id": entry.entry_id, "text": entry.text})

    async def _fail(self, job: Job) -> None:
        if not self._is_current(job):
            return
        entry = self._entries.get(job.entry_id)
        if entry is None:
            return
        entry.action = "failed"
        entry.error = ANALYSIS_FAILED_CODE
        await self.events.publish(
            "error",
            {"entry_id": entry.entry_id, "code": ANALYSIS_FAILED_CODE},
        )
        self.history.trim()
        self._drop_evicted_state()

    def _active_control(self, entry_id: str) -> tuple[Entry, ControlState]:
        entry = self._entries.get(entry_id)
        state = self._controls.get(entry_id)
        if entry is None or state is None or entry.action == "pending":
            raise KeyError(REQUEST_EXPIRED)
        return entry, state

    def _paid_refusal(self, language: Language) -> str | None:
        if self.cascade is None:
            return "no paid model is configured"
        refusal = getattr(self.cascade, "paid_refusal", None)
        return refusal(language) if refusal is not None else None

    async def _paid_refusal_fresh(
        self,
        language: Language,
        *,
        detail: bool = False,
    ) -> str | None:
        if self.cascade is None:
            return "no paid model is configured"
        refresh = getattr(self.cascade, "refresh_paid_availability", None)
        if refresh is not None:
            return await refresh(language, detail=detail)
        return self._paid_refusal(language)

    @staticmethod
    def _reset_reused_entry(  # noqa: PLR0913, PLR0917 - complete entry reset is explicit.
        entry: Entry,
        language: Language,
        word: str,
        lookup_only: bool,
        context: str,
        kind: JobKind,
    ) -> None:
        if kind != "rebuild":
            entry.word = word
        entry.lang = language.code
        entry.language = language.name
        entry.lookup_only = lookup_only
        entry.context = context
        entry.text = ""
        entry.action = "pending"
        entry.card_status = None
        entry.card_kinds = []
        entry.card_error = None
        entry.shape = None
        entry.segments = []
        entry.segment_kind = None
        entry.carded_sense = None
        entry.detail_available = False
        entry.detail_word = None
        entry.detail_model = None
        entry.paid_answer_available = False
        entry.no_audio = False
        entry.no_card_audio = False
        entry.card_kept = False
        entry.analysed_as = None
        entry.analysed_as_card = None
        entry.typo_suspected = False
        entry.showing_other_spelling = False
        entry.reverse_offered = False
        entry.foreign_language = None
        entry.error = None
        entry.model = None
        if kind != "rebuild":
            entry.audio_file = None
            entry.context_audio_file = None
        if kind == "switch":
            entry.detail_html = ""
            entry.detail_model = None

    def _drop_evicted_state(self) -> None:
        live = set(self._entries)
        for entry_id in set(self._revisions) - live:
            self._revisions.pop(entry_id, None)
            self._detail_revisions.pop(entry_id, None)
            self._controls.pop(entry_id, None)
            self._details_pending.discard(entry_id)
            self._restored_details.pop(entry_id, None)

    def _is_current(self, job: Job) -> bool:
        return self._revisions.get(job.entry_id) == job.revision

    def _is_detail_current(self, job: DetailJob) -> bool:
        return self._detail_revisions.get(job.entry_id) == job.revision


def visible_analysis(raw: str) -> str:
    """Hide the card payload and every partial delimiter from display."""
    delimiter_at = raw.find(CARD_DELIMITER)
    if delimiter_at >= 0:
        return raw[:delimiter_at]
    for length in range(min(len(raw), len(CARD_DELIMITER) - 1), 0, -1):
        if raw.endswith(CARD_DELIMITER[:length]):
            return raw[:-length]
    return raw


def _detail_word(state: ControlState) -> str:
    return state.carded_word or state.shown_spelling


def _suggestion_from(parsed: ParsedAnswer | None) -> str | None:
    return parsed.suggestion if isinstance(parsed, ParsedUnit) else None


def _segments_for(
    parsed: ParsedAnswer | None,
    job: Job,
) -> tuple[list[Segment], str | None]:
    if job.equivalents:
        # Ahead of anything the answer holds, and kept when there is no answer to show:
        # each is another word for what was typed, judged afresh when it is tapped.
        return list(job.equivalents), "equivalents"
    if isinstance(parsed, ParsedText):
        return parsed.segments, "text"
    if not isinstance(parsed, ParsedUnit):
        return [], None
    if job.intent == "unit" or len(split_words(job.word)) == 1:
        return _sense_segments(parsed), "senses"
    if parsed.segments:
        return parsed.segments, "expression"
    return _sense_segments(parsed), "senses"


def _sense_segments(parsed: ParsedUnit) -> list[Segment]:
    """Offer every sense, including the one just carded, with its own example context."""
    return [
        Segment(
            label=parsed.note.word,
            reason=joined_translations(meaning.translations),
            context=_sense_sentence(meaning),
        )
        for meaning in parsed.note.meanings
    ]


def _sense_sentence(meaning: Meaning) -> str:
    """The sentence a tap submits as its context, or nothing beyond the context bound.

    Cutting one to length would card a mangled sentence forever; a chip without a
    sentence still reaches the deck, as an ordinary bare submission of the word.
    """
    for example in meaning.examples:
        text = display_text(example.text, None)
        if text and len(text) <= MAX_CONTEXT_LENGTH:
            return text
    return ""


def _analysed_as(job: Job, parsed: ParsedAnswer | None) -> str | None:
    """The wording the entry is about, when the answer called it a correction of what
    was typed.

    Comparing the two spellings is not how this is decided. That comparison announced a
    normalisation as though it were an event — a German noun submitted with its article
    is the same word, and an inflected form given its lemma is the answer doing its job
    — so it fired on almost every submission and stopped being read, which is the one
    thing a notice like this cannot afford. Whether the reader typed something other
    than what they are reading about is the answer's judgement, and it makes it in
    ``word_relation``.
    """
    if not _declares_a_typo(parsed) or not isinstance(parsed, ParsedUnit):
        return None
    # The spellings are still compared, but only to keep the notice from reading
    # "X instead of X": an answer that calls a wording misspelled and then heads
    # itself with that same wording has announced nothing.
    if same_wording(parsed.note.word, parsed.typed, job.language):
        return None
    return parsed.note.word


def _reads_another_word(read_as: str, typed: str) -> bool:
    """Whether the lookup read the typed wording as a different one: its dictionary
    form, or the word a slip was meant to be."""
    return bool(read_as) and _folded(read_as) != _folded(typed)


def _folded(text: str) -> str:
    return unicodedata.normalize("NFC", text).casefold()


def _tab_refuses(job: Job, tab: Language) -> bool:
    check = validate_word if job.intent == "unit" else validate_text
    return check(job.word, tab) is not None


def _refuses(verdict: "Verdict | None | object") -> bool:
    return isinstance(verdict, Verdict) and not verdict.used


class _Attestation:
    """The parallel judgement: the task, and every way of reading it without losing it.

    It owns the task for the whole of a word, so the one place that ends it is the
    caller's ``finally`` — a judgement read past its grace is still running.
    """

    def __init__(self, task: "asyncio.Task[Verdict | None] | None") -> None:
        self._task = task
        self._verdict: Verdict | None = None
        self.pending = task is not None

    @property
    def refuses(self) -> bool:
        return _refuses(self._verdict)

    def poll(self) -> None:
        """Read the judgement if it has landed, leaving it running otherwise."""
        if self._task is not None and self._task.done():
            self._verdict, self.pending = _task_verdict(self._task), False

    async def lands_within(self, seconds: float) -> None:
        """Give the judgement a moment to arrive; a cancellation here is not swallowed."""
        if self._task is not None and self.pending:
            with suppress(TimeoutError):
                await asyncio.wait_for(asyncio.shield(self._task), seconds)
        self.poll()

    async def result(self) -> Verdict | None:
        """The judgement, waited for only as long as it can still matter."""
        await self.lands_within(ATTESTATION_GRACE_SECONDS)
        return self._verdict

    def cancel(self) -> None:
        if self._task is not None:
            _cancel_task(self._task)


def _task_verdict(task: "asyncio.Task[Verdict | None]") -> Verdict | None:
    if not task.done() or task.cancelled() or task.exception() is not None:
        return None
    return task.result()


def _corrected_headword(parsed: ParsedAnswer | None, job: Job) -> str | None:
    """The second wording a note would carry, where the answer replaced the submission.

    None where it declared a misspelling and still headed itself with the submission:
    there is no second wording to ask about, and asking the same question twice would
    let a re-roll of it overturn the answer the first call already gave.
    """
    if not isinstance(parsed, ParsedUnit) or parsed.word_relation != "typo":
        return None
    word = parsed.note.word
    if same_wording(word, parsed.typed, job.language):
        return None
    return word


def _declares_a_typo(parsed: ParsedAnswer | None) -> bool:
    return isinstance(parsed, ParsedUnit) and parsed.word_relation == "typo"


def _kept_the_misspelling(job: Job, parsed: ParsedUnit) -> bool:
    # Folded exactly as the relation itself was decided: a headword the parser called
    # a different spelling is one, and a headword it called the same wording is the
    # submission however its case or script is written.
    return (
        _declares_a_typo(parsed)
        and parsed.suggestion is not None
        and same_wording(parsed.note.word, parsed.typed, job.language)
    )


def _kept_previous_note(job: Job, stored: StoreResult) -> bool:
    """A job meant to replace a note stored none, so the note it had still stands."""
    return job.replace_note_id is not None and stored.note_id is None


def _voiced_context(job: Job) -> str:
    """The text a unit came from, when the unit's own audio does not already cover it."""
    return job.context if job.context and job.context != job.word else ""


def _same_text(left: str, right: str) -> bool:
    """Compare already-normalized identities without folding meaningful case."""
    return unicodedata.normalize("NFC", left) == unicodedata.normalize("NFC", right)


def _audio_result(task: asyncio.Task[Path | None], language: Language, text: str) -> Path | None:
    try:
        return task.result()
    except asyncio.CancelledError:
        worker = asyncio.current_task()
        if worker is not None and worker.cancelling():
            raise
        return None
    except Exception:  # noqa: BLE001
        logger.exception("pronunciation failed for %s/%r", language.code, text)
        return None


def _cancel_task(task: asyncio.Task[Path | None]) -> None:
    task.add_done_callback(_consume_audio_task)
    if not task.done():
        task.cancel()


def _consume_audio_task(task: asyncio.Task[Path | None]) -> None:
    with suppress(asyncio.CancelledError):
        try:
            task.result()
        except Exception:  # noqa: BLE001
            logger.exception("abandoned pronunciation task failed")
