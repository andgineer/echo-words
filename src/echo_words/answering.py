"""One submission, from the prompt to the finished entry."""

import logging
from collections.abc import Callable
from contextlib import aclosing
from dataclasses import asdict
from pathlib import Path
from typing import Protocol

from echo_words.anki import CardStore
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
from echo_words.backend import Cascade, PaidRefusal
from echo_words.broker import BackendError
from echo_words.card import ParsedAnswer, ParsedText, ParsedUnit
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
from echo_words.language_route import LanguageRouter
from echo_words.lexicon import DictionaryLookup, UsageLookup, absent_from_references
from echo_words.prompt import build_prompt, extract_answer
from echo_words.recordings import AudioFetcher, Recordings
from echo_words.reverse_lookup import ReverseLookup
from echo_words.sanitizer import sanitize_html

UPDATE_INTERVAL_SECONDS = 0.5

logger = logging.getLogger(__name__)


class Clock(Protocol):
    def __call__(self) -> float: ...


class Answering:
    """Runs a submission to its end and leaves the entry saying what came of it."""

    def __init__(  # noqa: PLR0913 - every boundary one answer touches is named.
        self,
        cascade: Cascade | None,
        *,
        target_lang: str,
        events: EventHub,
        history: History,
        controls: dict[str, ControlState],
        anki: CardStore | None,
        audio: AudioFetcher,
        audio_timeout: float,
        dictionary: DictionaryLookup,
        usage: UsageLookup,
        clock: Clock,
        reverse_lookup: ReverseLookup,
        router: LanguageRouter,
        is_current: Callable[[Job], bool],
        paid_refusal: PaidRefusal,
        drop_evicted_state: Callable[[], None],
    ) -> None:
        self.cascade = cascade
        self.target_lang = target_lang
        self.events = events
        self.history = history
        self._entries = history.entries
        self._controls = controls
        self.anki = anki
        self.audio = audio
        self.audio_timeout = audio_timeout
        self.dictionary = dictionary
        self.usage = usage
        self._clock = clock
        self._reverse_lookup = reverse_lookup
        self._router = router
        self._is_current = is_current
        self._paid_refusal = paid_refusal
        self._drop_evicted_state = drop_evicted_state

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
        answer = await self._reverse_lookup.answer(job, bought=True)
        if not self._is_current(job):
            return None
        if answer is None:
            await self.fail(job)
            return None
        if answer.verdict == "not_a_word":
            not_a_word = StoreResult(REVERSE_NOT_A_WORD_STATUS, REVERSE_NOT_A_WORD_STATUS)
            await self._finish_entry(entry, "", "", None, not_a_word)
            return None
        return await self._router.reversed_job(job, entry, answer)

    async def _answer(self, job: Job) -> Job | None:  # noqa: C901, PLR0911, PLR0912, PLR0915
        """Answer a submission in its tab's language, or hand back the job it turned into."""
        entry = self._entries[job.entry_id]
        recordings = Recordings(self.audio, self.audio_timeout, job)
        raw = ""
        last_published = ""
        last_update_at: float | None = None
        run_begun = job.kind != "rebuild"

        async def begin_rebuild() -> None:
            nonlocal run_begun
            entry.answer = entry.answer.rebuilding()
            run_begun = True
            await self.events.publish("reset", entry.answer_event())

        async def reset() -> None:
            nonlocal raw, last_published, last_update_at
            if not self._is_current(job):
                return
            raw = ""
            last_published = ""
            last_update_at = None
            entry.answer.text = ""
            await self.events.publish("reset", entry.answer_event())

        attestation = Attestation(attestation_task(self.cascade, job))
        try:
            if self.cascade is None:
                await self.fail(job)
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
                return parsed is not None and declares_a_typo(parsed)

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
                        if not run_begun:
                            await begin_rebuild()
                        raw += delta
                        if attestation.pending:
                            # Waited for once, briefly, so the first characters are not
                            # held back until the article's next chunk happens to
                            # arrive; after that the judgement is read, never waited
                            # for, and it keeps the answer withheld until it lands.
                            if not paint_waited:
                                paint_waited = True
                                await attestation.before_first_paint()
                            attestation.poll()
                        # Nothing is shown until the wording has been vouched for, and
                        # an unfinished judgement has not vouched for anything.
                        # Streaming first and blanking afterwards is the reader having
                        # seen the fabrication.
                        withheld = attestation.pending or attestation.refuses
                        visible = "" if withheld else sanitize_html(visible_analysis(raw))
                        entry.answer.text = visible
                        last_published, last_update_at = await self._publish_progress(
                            entry,
                            visible,
                            last_published,
                            last_update_at,
                        )
                    if not run_begun and self._is_current(job):
                        await begin_rebuild()
                    if getattr(completion, "oversized", False):
                        parsed = None
                        quality = 0.0
                    else:
                        quality = 1.0 if complete(raw) else 0.0
                    await completion.record_quality(quality)
            except BackendError as exc:
                if job.kind == "rebuild" and not run_begun:
                    await self.events.publish(
                        "control_error",
                        {"entry_id": entry.entry_id, "message": str(exc)},
                    )
                    return None
                await self._handle_backend_error(job, entry, last_published)
                return None
            if not self._is_current(job):
                return None
            route = await self._router.route(job, entry, raw, attestation)
            if route.job is not None or not self._is_current(job):
                return route.job
            answer = entry.answer
            foreign = route.foreign is not None
            if foreign:
                # The reader is not learning this language: the answer stays as written,
                # and nothing of it is carded, spoken in the tab's voice or offered.
                parsed = None
                audio_path = context_audio_path = card_audio_path = None
            else:
                audio_path, context_audio_path, card_audio_path = await recordings.paths(parsed)
            attested = await attestation.result()
            # A correction overrules the standalone refusal: nobody writes `recieve` —
            # being a misspelling is what that means (spec/decision-answer-shape.md).
            # What the note then carries is the correction, and the judgement never saw
            # it, so it is asked again about that wording. Without this a coinage the
            # judgement refused is carded whenever the answer "corrects" it into a
            # second invention, which is the one case where the refusal is discarded
            # and nothing takes its place.
            refused = refuses(attested)
            if refused and declares_a_typo(parsed):
                corrected = corrected_headword(parsed, job)
                refused = corrected is not None and refuses(
                    await attest(self.cascade, job, corrected, suffix="-correction"),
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
                and declares_a_typo(parsed)
                and isinstance(parsed, ParsedUnit)
                and not same_text(parsed.typed, parsed.note.word)
            ):
                audio_path = card_audio_path
            answer.audio_file = audio_path.name if audio_path else None
            answer.no_audio = audio_path is None and stored.status not in {
                UNATTESTED_STATUS,
                FOREIGN_STATUS,
            }
            answer.no_card_audio = stored.action == "added" and card_audio_path is None
            # A status that says nothing was carded must not stand over a surviving note.
            answer.card_kept = _kept_previous_note(job, stored)
            answer.analysed_as = analysed_as(job, parsed)
            answer.analysed_as_card = (
                parsed.note.card_word
                if answer.analysed_as is not None and isinstance(parsed, ParsedUnit)
                else None
            )
            answer.typo_suspected = declares_a_typo(parsed)
            absent, search_url = False, None
            # Asked of the headword, being what the note teaches, and only once this run has
            # stored one: the warning is about its card.
            if stored.action == "added" and isinstance(parsed, ParsedUnit):
                absent, search_url = await absent_from_references(
                    parsed.note.word,
                    job.language,
                    self.dictionary,
                    self.usage,
                )
            answer.not_in_references = absent
            answer.usage_search_url = search_url
            withheld = stored.status == UNATTESTED_STATUS
            if withheld:
                # Everything read out of a withheld answer goes with it: a chip is the
                # same invention one tap away, and a detail is the article again.
                answer.text = raw = ""
                last_published = ""
                parsed = None
                answer.analysed_as = answer.analysed_as_card = None
                answer.typo_suspected = False
            answer.context_audio_file = context_audio_path.name if context_audio_path else None
            suggestion = self._correction_target(job, parsed)
            chips, segment_kind = segments_for(parsed, job)
            answer.segments = [asdict(segment) for segment in chips]
            answer.segment_kind = segment_kind
            answer.carded_sense = (
                parsed.note.sense
                if isinstance(parsed, ParsedUnit)
                and segment_kind == "senses"
                and stored.status == ADDED_STATUS
                else None
            )
            answer.shape = parsed.kind if parsed is not None else None
            answer.model = getattr(completion, "llm_name", None)
            paid_ready = (
                await self._paid_refusal(job.language, detail=answer.shape == "text") is None
            )
            answer.detail_available = answer.shape is not None and paid_ready
            # The payload failed where the article did not. The paid answer is offered
            # rather than taken, because the analysis in front of the reader is usually
            # a good one and only they can say it is worth replacing.
            answer.paid_answer_available = stored.status == CARD_FAILED_STATUS and paid_ready
            answer.foreign_language = route.foreign
            answer.reverse_offered = (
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
            if answer.shape == "unit":
                answer.detail_word = self._controls[job.entry_id].headword
            elif answer.shape == "text":
                answer.detail_word = entry.word
            await self._finish_entry(entry, raw, last_published, suggestion, stored)
        finally:
            recordings.cancel()
            attestation.cancel()
        return None

    async def _store_card(
        self,
        job: Job,
        parsed: ParsedAnswer | None,
        audio_path: Path | None,
    ) -> StoreResult:
        if isinstance(parsed, ParsedText) or job.lookup_only:
            status = TEXT_STATUS if isinstance(parsed, ParsedText) else LOOKUP_ONLY_STATUS
            return StoreResult(status, "lookup")
        if not isinstance(parsed, ParsedUnit) or self.anki is None:
            return StoreResult(CARD_FAILED_STATUS, "failed")
        if kept_the_misspelling(job, parsed):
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
        answer = entry.answer
        final = sanitize_html(visible_analysis(raw))
        answer.text = final
        if final != last_published:
            await self._publish_update(entry)
        answer.action = stored.action
        answer.card_status = stored.status
        answer.card_kinds = list(stored.kinds)
        answer.card_error = stored.error
        answer.suggestion = suggestion
        answer.shown_spelling = entry.word
        control = self._controls.get(entry.entry_id)
        # Which way the offer points: towards the suggestion, or back to what was
        # typed. Without it the entry would call the learner's own spelling the
        # usual one as soon as they switched away from it.
        answer.showing_other_spelling = bool(
            control
            and control.suggestion
            and control.shown_spelling.casefold() != control.input_word.casefold(),
        )
        await self.events.publish("done", entry.answer_event())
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
        parsed_suggestion = suggestion_from(parsed)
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
        return suggestion_from(parsed)

    async def _handle_backend_error(self, job: Job, entry: Entry, last_published: str) -> None:
        if not self._is_current(job):
            return
        if entry.answer.text != last_published:
            await self._publish_update(entry)
        await self.fail(job)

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
        await self.events.publish("update", {"entry_id": entry.entry_id, "text": entry.answer.text})

    async def fail(self, job: Job) -> None:
        if not self._is_current(job):
            return
        entry = self._entries.get(job.entry_id)
        if entry is None:
            return
        entry.answer.action = "failed"
        entry.answer.error = ANALYSIS_FAILED_CODE
        await self.events.publish(
            "error",
            {"entry_id": entry.entry_id, "code": ANALYSIS_FAILED_CODE},
        )
        self.history.trim()
        self._drop_evicted_state()


def _kept_previous_note(job: Job, stored: StoreResult) -> bool:
    """A job meant to replace a note stored none, so the note it had still stands."""
    return job.replace_note_id is not None and stored.note_id is None
