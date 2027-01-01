"""One submission, from the prompt to the finished entry."""

import logging
from collections.abc import Awaitable, Callable
from contextlib import aclosing
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Protocol

from echo_words.anki_store import CardStore
from echo_words.answer_parser import extract_answer
from echo_words.answer_reading import (
    analysed_as,
    corrected_headword,
    declares_a_typo,
    kept_the_misspelling,
    same_text,
    segments_for,
    suggestion_from,
    visible_analysis,
)
from echo_words.attestation import Attestation, attest, attestation_task, refuses
from echo_words.broker import BackendError
from echo_words.card import ParsedAnswer, ParsedText, ParsedUnit
from echo_words.cascade import Cascade, PaidRefusal, told_to_the_page
from echo_words.completion import Completion
from echo_words.dictionary import Recovery
from echo_words.events import EventHub
from echo_words.history import Entry, History
from echo_words.jobs import (
    ADDED_STATUS,
    ANALYSIS_FAILED_CODE,
    CARD_FAILED_STATUS,
    FOREIGN_STATUS,
    LOOKUP_ONLY_STATUS,
    MISSPELLED_STATUS,
    REVERSE_NOT_A_WORD_STATUS,
    TEXT_STATUS,
    UNATTESTED_STATUS,
    ControlState,
    Job,
    StoreResult,
)
from echo_words.language_route import LanguageRouter, LineRoute
from echo_words.languages import Language
from echo_words.prompt import build_prompt
from echo_words.recordings import NO_AUDIO, AnswerAudio, Recordings
from echo_words.sanitizer import sanitize_html

UPDATE_INTERVAL_SECONDS = 0.5

logger = logging.getLogger(__name__)


type ChoiceLookup = Callable[[str, Language], Awaitable[Recovery]]


class Clock(Protocol):
    def __call__(self) -> float: ...


@dataclass
class _Run:
    """One model answer as it arrives, and how much of it the page has been shown."""

    raw: str = ""
    parsed: ParsedAnswer | None = None
    model: str | None = None
    shown: str = ""
    shown_at: float | None = None

    def begin_again(self) -> None:
        self.raw = self.shown = ""
        self.shown_at = None

    def withhold(self) -> None:
        """Everything read out of a withheld answer goes with it: a chip is the same
        invention one tap away, and a detail is the article again."""
        self.raw = self.shown = ""
        self.parsed = None


class Answering:
    """Runs a submission to its end and leaves the entry saying what came of it."""

    def __init__(  # noqa: PLR0913 - every boundary one answer touches is named.
        self,
        cascade: Cascade | None,
        *,
        target_lang: str,
        events: EventHub,
        history: History,
        control_states: dict[str, ControlState],
        anki: CardStore | None,
        record: Callable[[Job], Recordings],
        absent_from_references: Callable[[str, Language], Awaitable[tuple[bool, str | None]]],
        choices: ChoiceLookup | None,
        router: LanguageRouter,
        is_current: Callable[[Job], bool],
        paid_refusal: PaidRefusal,
        clock: Clock,
    ) -> None:
        self._cascade = cascade
        self._target_lang = target_lang
        self._events = events
        self._history = history
        self._entries = history.entries
        self._control_states = control_states
        self._anki = anki
        self._record = record
        self._absent_from_references = absent_from_references
        self._choices = choices
        self._router = router
        self._is_current = is_current
        self._paid_refusal = paid_refusal
        self._clock = clock

    async def run(self, job: Job) -> None:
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
        route = await self._router.reverse(job, entry, bought=True)
        if route is None:
            await self.fail(job)
            return None
        if route.reverse_refused:
            not_a_word = StoreResult(REVERSE_NOT_A_WORD_STATUS, REVERSE_NOT_A_WORD_STATUS)
            await self._finish(entry, _Run(), not_a_word)
        return route.job

    async def _answer(self, job: Job) -> Job | None:
        """Answer a submission in its tab's language, or hand back the job it turned into."""
        entry = self._entries[job.entry_id]
        recordings = self._record(job)
        attestation = Attestation(attestation_task(self._cascade, job))
        try:
            run = await self._stream(job, entry, attestation)
            if run is None:
                return None
            route = await self._router.route(job, entry, run.raw, attestation)
            if route.job is not None or not self._is_current(job):
                return route.job
            if route.foreign is not None:
                # The reader is not learning this language: the answer stays as written,
                # and nothing of it is carded, spoken in the tab's voice or offered.
                run.parsed = None
                audio = NO_AUDIO
            else:
                audio = await recordings.paths(run.parsed)
            refused = await self._refused(job, run.parsed, attestation)
            stored = await self._store(job, run.parsed, route, audio.card, refused=refused)
            audio = self._playable(job, run.parsed, stored, audio)
            if stored.status == UNATTESTED_STATUS:
                run.withhold()
                if job.typed and job.kind == "submit" and self._choices is not None:
                    recovery = await self._choices(job.word, job.language)
                    if not self._is_current(job):
                        return None
                    entry.answer.word_choices = recovery.choices
                    entry.answer.text_matches = list(recovery.matches)
                    entry.answer.usage_search_url = recovery.search_url
            await self._describe(job, entry, run, route, stored, audio)
            await self._finish(entry, run, stored)
        finally:
            recordings.cancel()
            attestation.cancel()
        return None

    async def _stream(self, job: Job, entry: Entry, attestation: Attestation) -> _Run | None:
        """The whole answer, painted as it arrives; None when the job ends without one."""
        if self._cascade is None:
            await self.fail(job)
            return None
        run = _Run()
        # Until a rebuild's paid call is admitted, the answer it would replace stands.
        begun = job.kind != "rebuild"

        async def begin() -> None:
            nonlocal begun
            begun = True
            entry.answer = entry.answer.rebuilding()
            await self._events.publish("reset", entry.answer_event())

        try:
            async with aclosing(self._ask(self._cascade, job, entry, run)) as completion:
                async for delta in completion:
                    if not self._is_current(job):
                        return None
                    if not begun:
                        await begin()
                    run.raw += delta
                    await self._paint(entry, run, withheld=await attestation.withholds())
                if not begun and self._is_current(job):
                    await begin()
                if getattr(completion, "oversized", False):
                    run.parsed = None
                else:
                    self._read(job, run, run.raw)
                await completion.record_quality(0.0 if run.parsed is None else 1.0)
        except BackendError as exc:
            if begun:
                await self._break_off(job, entry, run)
            else:
                await self._events.publish(
                    "control_error",
                    {"entry_id": entry.entry_id, "message": told_to_the_page(exc)},
                )
            return None
        run.model = getattr(completion, "llm_name", None)
        return run if self._is_current(job) else None

    def _ask(self, cascade: Cascade, job: Job, entry: Entry, run: _Run) -> Completion:
        prompt = build_prompt(
            job.language,
            job.asked,
            self._target_lang,
            context=job.context,
            unit_intent=job.intent == "unit",
            typed=job.typed,
        )
        if job.paid_only:
            return cascade.stream_paid(prompt, job.language, trace_id=job.entry_id)

        async def reset() -> None:
            if not self._is_current(job):
                return
            run.begin_again()
            entry.answer.text = ""
            await self._events.publish("reset", entry.answer_event())

        def hand_over(answer: str) -> bool:
            """Whether the paid model decides instead, over a usable pool answer.

            Only a declared misspelling: the paid models correct all six registered
            ones against the pool's four, while they withhold fewer coinages, so a
            refusal stays here rather than being overturned by a weaker judge.
            """
            return self._read(job, run, answer) and declares_a_typo(run.parsed)

        return cascade.stream_completion(
            prompt,
            job.language,
            trace_id=job.entry_id,
            on_reset=reset,
            usable=lambda answer: self._read(job, run, answer),
            hand_over=hand_over,
        )

    def _read(self, job: Job, run: _Run, answer: str) -> bool:
        """Read the answer's card block, and whether it left one the caller can use."""
        run.parsed = extract_answer(
            answer,
            job.asked,
            job.language,
            unit_intent=job.intent == "unit",
            context=job.context,
            target=self._target_lang,
        )
        return run.parsed is not None

    async def _paint(self, entry: Entry, run: _Run, *, withheld: bool) -> None:
        # Nothing is shown until the wording has been vouched for. Streaming first and
        # blanking afterwards is the reader having seen the fabrication.
        visible = "" if withheld else sanitize_html(visible_analysis(run.raw))
        entry.answer.text = visible
        if visible == run.shown:
            return
        now = self._clock()
        if run.shown_at is not None and now - run.shown_at < UPDATE_INTERVAL_SECONDS:
            return
        await self._publish_update(entry)
        run.shown, run.shown_at = visible, now

    async def _break_off(self, job: Job, entry: Entry, run: _Run) -> None:
        """Leave what did arrive on the page, and say the answer never came."""
        if not self._is_current(job):
            return
        if entry.answer.text != run.shown:
            await self._publish_update(entry)
        await self.fail(job)

    async def _refused(
        self,
        job: Job,
        parsed: ParsedAnswer | None,
        attestation: Attestation,
    ) -> bool:
        """Whether the judgement withholds the wording this answer is about."""
        if not refuses(await attestation.result()):
            return False
        if not declares_a_typo(parsed):
            return True
        # A correction overrules the standalone refusal: nobody writes `recieve` —
        # being a misspelling is what that means (spec/decision-answer-shape.md).
        # What the note then carries is the correction, and the judgement never saw
        # it, so it is asked again about that wording. Without this a coinage the
        # judgement refused is carded whenever the answer "corrects" it into a
        # second invention, which is the one case where the refusal is discarded
        # and nothing takes its place.
        corrected = corrected_headword(parsed, job)
        return corrected is not None and refuses(
            await attest(self._cascade, job, corrected, suffix="-correction"),
        )

    async def _store(
        self,
        job: Job,
        parsed: ParsedAnswer | None,
        route: LineRoute,
        card_audio: Path | None,
        *,
        refused: bool,
    ) -> StoreResult:
        if route.foreign is not None:
            # Ahead of the refusal: the judgement is about the tab's language, which
            # a word of another one is rightly not used in.
            stored = StoreResult(FOREIGN_STATUS, FOREIGN_STATUS)
        elif refused:
            # A refused lookup is still a lookup: it made no card either way.
            stored = StoreResult(UNATTESTED_STATUS, "lookup" if job.lookup_only else "unattested")
        else:
            stored = await self._store_card(job, parsed, card_audio)
        kept = stored.note_id is None and self._replaced(job) is not None
        return replace(stored, kept_previous=kept)

    def _replaced(self, job: Job) -> tuple[int, str | None] | None:
        """The note this run replaces and its recording, as they stand now: the reader
        may have deleted the card since the run was queued."""
        state = self._control_states.get(job.entry_id)
        if job.kind == "submit" or state is None or state.note_id is None:
            return None
        return state.note_id, state.media_filename

    def _playable(
        self,
        job: Job,
        parsed: ParsedAnswer | None,
        stored: StoreResult,
        audio: AnswerAudio,
    ) -> AnswerAudio:
        """The recordings the entry offers, once it is known what became of its card."""
        if stored.status == UNATTESTED_STATUS:
            # Speaking a string the answer would not vouch for tells the reader it
            # is a word, which is the claim the answer refused to make. Detaching is
            # all that is done here: a recording is addressed by its text, so the
            # same file may already be serving another live entry.
            return NO_AUDIO
        if (
            audio.card is not None
            and declares_a_typo(parsed)
            and isinstance(parsed, ParsedUnit)
            and not same_text(parsed.typed, parsed.note.word)
        ):
            # A corrected misspelling is not a word anyone says, so the player must
            # speak the headword the note was made about rather than teaching the
            # reader to pronounce the slip the answer just fixed.
            return audio._replace(submitted=audio.card)
        if job.kind == "switch" and stored.kept_previous:
            # The entry stays on the note it had and keeps playing the recording of
            # the spelling that note carries.
            return audio._replace(submitted=self._control_states[job.entry_id].audio_path)
        return audio

    async def _describe(  # noqa: PLR0913, PLR0917 - the complete result is explicit.
        self,
        job: Job,
        entry: Entry,
        run: _Run,
        route: LineRoute,
        stored: StoreResult,
        audio: AnswerAudio,
    ) -> None:
        """Write what the run came to onto the entry's answer and its control state."""
        answer, parsed = entry.answer, run.parsed
        unit = parsed if isinstance(parsed, ParsedUnit) else None
        answer.model = run.model
        answer.shape = parsed.kind if parsed is not None else None
        answer.audio_file = audio.submitted.name if audio.submitted else None
        answer.context_audio_file = audio.context.name if audio.context else None
        answer.no_audio = audio.submitted is None and stored.status not in {
            UNATTESTED_STATUS,
            FOREIGN_STATUS,
        }
        answer.no_card_audio = stored.action == "added" and audio.card is None
        # A status that says nothing was carded must not stand over a surviving note.
        answer.card_kept = stored.kept_previous
        answer.analysed_as = analysed_as(job, parsed)
        answer.analysed_as_card = (
            unit.note.card_word if unit is not None and answer.analysed_as is not None else None
        )
        answer.typo_suspected = declares_a_typo(parsed)
        answer.suggestion = self._correction_target(job, parsed)
        chips, answer.segment_kind = segments_for(parsed, job)
        answer.segments = [asdict(segment) for segment in chips]
        answer.carded_sense = (
            unit.note.sense
            if unit is not None
            and answer.segment_kind == "senses"
            and stored.status == ADDED_STATUS
            else None
        )
        answer.foreign_language = route.foreign
        answer.reverse_offered = (
            job.offers_reverse and not route.reverse_refused and stored.status == UNATTESTED_STATUS
        )
        # Asked of the headword, being what the note teaches, and only once this run has
        # stored one: the warning is about its card.
        if stored.action == "added" and unit is not None:
            (
                answer.not_in_references,
                answer.usage_search_url,
            ) = await self._absent_from_references(unit.note.word, job.language)
        # Asked after every answer, because the asking also refreshes what the automatic
        # step-up of the next one knows of the paid model's key.
        paid_ready = await self._paid_refusal(job.language) is None
        # The payload failed where the article did not. The paid answer is offered
        # rather than taken, because the analysis in front of the reader is usually
        # a good one and only they can say it is worth replacing.
        answer.paid_answer_available = stored.status == CARD_FAILED_STATUS and paid_ready
        self._update_state(job, parsed, stored, audio)
        if answer.shape == "unit":
            answer.detail_word = self._control_states[job.entry_id].headword
        elif answer.shape == "text":
            answer.detail_word = entry.word

    async def _store_card(
        self,
        job: Job,
        parsed: ParsedAnswer | None,
        audio_path: Path | None,
    ) -> StoreResult:
        if isinstance(parsed, ParsedText) or job.lookup_only:
            status = TEXT_STATUS if isinstance(parsed, ParsedText) else LOOKUP_ONLY_STATUS
            return StoreResult(status, "lookup")
        if not isinstance(parsed, ParsedUnit) or self._anki is None:
            return StoreResult(CARD_FAILED_STATUS, "failed")
        if kept_the_misspelling(job, parsed):
            # The answer called the submission misspelled and still headed itself with
            # it, so the only card it offers teaches the spelling it just called wrong.
            return StoreResult(MISSPELLED_STATUS, "misspelled")
        note = parsed.note
        try:
            replaced = self._replaced(job)
            if replaced is not None:
                note_id, media_filename = replaced
                result = await self._anki.replace_note(
                    note_id,
                    note,
                    job.language.deck,
                    audio_path,
                    media_filename,
                )
            else:
                result = await self._anki.add_note(note, job.language.deck, audio_path)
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

    async def _finish(self, entry: Entry, run: _Run, stored: StoreResult) -> None:
        answer = entry.answer
        answer.text = sanitize_html(visible_analysis(run.raw))
        if answer.text != run.shown:
            await self._publish_update(entry)
        answer.action = stored.action
        answer.card_status = stored.status
        answer.card_kinds = list(stored.kinds)
        answer.card_error = stored.error
        answer.shown_spelling = entry.word
        control = self._control_states.get(entry.entry_id)
        # Which way the offer points: towards the suggestion, or back to what was
        # typed. Without it the entry would call the learner's own spelling the
        # usual one as soon as they switched away from it.
        answer.showing_other_spelling = bool(
            control
            and control.suggestion
            and control.shown_spelling.casefold() != control.input_word.casefold(),
        )
        await self._events.publish("done", entry.answer_event())

    def _update_state(
        self,
        job: Job,
        parsed: ParsedAnswer | None,
        stored: StoreResult,
        audio: AnswerAudio,
    ) -> None:
        parsed_suggestion = suggestion_from(parsed)
        existing = self._control_states.get(job.entry_id)
        if existing is None:
            existing = ControlState(
                input_word=job.word,
                suggestion=parsed_suggestion,
                language=job.language,
                lookup_only=job.lookup_only,
                shown_spelling=job.word,
                context=job.context,
            )
            self._control_states[job.entry_id] = existing
        elif job.kind == "submit":
            existing.input_word = job.word
            existing.suggestion = parsed_suggestion
        if job.kind != "rebuild":
            existing.shown_spelling = job.word
        existing.context_audio_path = audio.context
        existing.equivalents = job.equivalents
        if not stored.kept_previous:
            existing.note_id = stored.note_id
            existing.media_filename = stored.media_filename
            existing.audio_path = audio.submitted
            existing.card_audio_path = audio.card
            existing.carded_word = parsed.note.word if isinstance(parsed, ParsedUnit) else None
        if job.kind == "submit":
            self._history.bump(job.language.code, stored.action)

    def _correction_target(self, job: Job, parsed: ParsedAnswer | None) -> str | None:
        if job.kind == "switch":
            state = self._control_states.get(job.entry_id)
            if state is None or not state.suggestion:
                return None
            if job.word.casefold() == state.input_word.casefold():
                return state.suggestion
            return state.input_word
        if job.kind == "rebuild":
            state = self._control_states.get(job.entry_id)
            if state is not None and state.suggestion:
                # A rebuild carries the carded headword, not the spelling on screen.
                return (
                    state.input_word
                    if state.shown_spelling.casefold() != state.input_word.casefold()
                    else state.suggestion
                )
        return suggestion_from(parsed)

    async def _publish_update(self, entry: Entry) -> None:
        await self._events.publish(
            "update", {"entry_id": entry.entry_id, "text": entry.answer.text}
        )

    async def fail(self, job: Job) -> None:
        if not self._is_current(job):
            return
        entry = self._entries.get(job.entry_id)
        if entry is None:
            return
        entry.answer.action = "failed"
        entry.answer.error = ANALYSIS_FAILED_CODE
        await self._events.publish(
            "error",
            {"entry_id": entry.entry_id, "code": ANALYSIS_FAILED_CODE},
        )
