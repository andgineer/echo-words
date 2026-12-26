"""The recordings of one answer: of what was submitted, of its context and of its card."""

import asyncio
import logging
from collections.abc import Callable, Coroutine
from contextlib import suppress
from pathlib import Path
from typing import Any, NamedTuple

from echo_words.answer_reading import same_text
from echo_words.card import ParsedAnswer, ParsedUnit
from echo_words.jobs import Job
from echo_words.languages import Language

MAX_POST_GENERATION_AUDIO_WAIT_SECONDS = 10

AudioFetcher = Callable[[str, Language], Coroutine[Any, Any, Path | None]]

logger = logging.getLogger(__name__)


class AnswerAudio(NamedTuple):
    """The recordings of the submission, of its context and of the card."""

    submitted: Path | None
    context: Path | None
    card: Path | None


NO_AUDIO = AnswerAudio(None, None, None)


class Recordings:
    """Fetched from the moment a submission starts, and waited for once, under one deadline."""

    def __init__(self, fetch: AudioFetcher, timeout: float, job: Job) -> None:
        self._fetch = fetch
        self._timeout = timeout
        self._job = job
        self._submitted_task: asyncio.Task[Path | None] | None = None
        self._context_task: asyncio.Task[Path | None] | None = None
        if job.kind != "rebuild":
            self._submitted_task = asyncio.create_task(
                fetch(job.word, job.language),
                name=f"echo-words-audio-{job.entry_id}",
            )
        # The text a unit was taken from is voiced too: its card can only carry the unit.
        self._context = _voiced_context(job)
        if job.kind != "rebuild" and self._context:
            self._context_task = asyncio.create_task(
                fetch(self._context, job.language),
                name=f"echo-words-context-audio-{job.entry_id}",
            )

    async def paths(  # noqa: C901, PLR0912 - three roles share one deadline.
        self,
        parsed: ParsedAnswer | None,
    ) -> AnswerAudio:
        job, context = self._job, self._context
        submitted_task, context_task = self._submitted_task, self._context_task
        tasks: dict[asyncio.Task[Path | None], str] = {}
        if submitted_task is not None:
            tasks[submitted_task] = job.word
        if context_task is not None:
            tasks[context_task] = context

        card_task: asyncio.Task[Path | None] | None = None
        card_audio = None
        if not job.lookup_only and isinstance(parsed, ParsedUnit):
            headword = parsed.note.word
            if job.carded_word and same_text(job.carded_word, headword):
                card_audio = job.kept_card_audio
            elif same_text(job.word, headword):
                card_task = submitted_task
                if card_task is None:
                    card_audio = job.kept_audio
            else:
                card_task = asyncio.create_task(
                    self._fetch(headword, job.language),
                    name=f"echo-words-card-audio-{job.entry_id}",
                )
                tasks[card_task] = headword

        pending: set[asyncio.Task[Path | None]] = set()
        try:
            if tasks:
                _done, pending = await asyncio.wait(
                    set(tasks),
                    timeout=min(self._timeout, MAX_POST_GENERATION_AUDIO_WAIT_SECONDS),
                )
        except BaseException:
            for task in tasks:
                cancel_task(task)
            raise
        for task in pending:
            logger.warning(
                "pronunciation timed out for %s/%r",
                job.language.code,
                tasks[task],
            )
            cancel_task(task)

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
        self._submitted_task = self._context_task = None
        return AnswerAudio(submitted_audio, context_audio, card_audio)

    def cancel(self) -> None:
        """End the fetches nobody has waited for."""
        for pending in (self._submitted_task, self._context_task):
            if pending is not None:
                cancel_task(pending)


def _voiced_context(job: Job) -> str:
    """The text a unit came from, when the unit's own audio does not already cover it."""
    return job.context if job.context and job.context != job.word else ""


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


def cancel_task(task: asyncio.Task[Path | None]) -> None:
    task.add_done_callback(_consume_audio_task)
    if not task.done():
        task.cancel()


def _consume_audio_task(task: asyncio.Task[Path | None]) -> None:
    with suppress(asyncio.CancelledError):
        try:
            task.result()
        except Exception:  # noqa: BLE001
            logger.exception("abandoned pronunciation task failed")
