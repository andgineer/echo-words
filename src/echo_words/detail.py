"""The deeper article: a second answer to a finished entry, from a paid model of its own."""

from collections.abc import Callable, Mapping
from contextlib import aclosing

from echo_words.answer_reading import visible_analysis
from echo_words.backend import Cascade, PaidRefusal, told_to_the_page
from echo_words.broker import BackendError
from echo_words.events import EventHub
from echo_words.history import Answer, Entry
from echo_words.i18n import DEFAULT_LOCALE, message
from echo_words.jobs import (
    DETAIL_FAILED_CODE,
    REQUEST_EXPIRED,
    ActiveControl,
    DetailJob,
    DetailSubject,
)
from echo_words.prompt import build_deep_translation_prompt, build_extended_prompt
from echo_words.sanitizer import sanitize_html

# An entry this process knows only because the page asked for its deeper article.
RESTORED_ACTION = "restored"


class DeeperArticle:
    def __init__(  # noqa: PLR0913 - what one article needs is named.
        self,
        cascade: Cascade | None,
        *,
        target_lang: str,
        events: EventHub,
        entries: Mapping[str, Entry],
        active_control: ActiveControl,
        register: Callable[[Entry], None],
        paid_refusal: PaidRefusal,
        enqueue: Callable[[DetailJob], None],
    ) -> None:
        self._cascade = cascade
        self._target_lang = target_lang
        self._events = events
        self._entries = entries
        self._active_control = active_control
        self._register = register
        self._paid_refusal = paid_refusal
        self._enqueue = enqueue
        self.pending: set[str] = set()
        self._revisions: dict[str, int] = {}
        self._restored: dict[str, DetailSubject] = {}

    def supersede(self, entry_id: str) -> None:
        """The entry is about another word from here, so an article asked for is not its."""
        self._revisions[entry_id] = self._revision(entry_id) + 1

    def forget(self, entry_id: str) -> None:
        self._revisions.pop(entry_id, None)
        self.pending.discard(entry_id)
        self._restored.pop(entry_id, None)

    async def request(
        self,
        entry_id: str,
        *,
        locale: str = DEFAULT_LOCALE,
        restored: DetailSubject | None = None,
    ) -> dict[str, object]:
        entry, subject = self._target(entry_id, restored, locale)
        if entry_id in self.pending:
            return {"entry_id": entry_id, "queued": True}
        if entry.answer.detail_html:
            return {"entry_id": entry_id, "detail_html": entry.answer.detail_html, "cached": True}
        revision = self._revision(entry_id)
        refusal = await self._paid_refusal(subject.language, detail=True)
        # Availability refresh yields, so another request may have queued or finished it.
        if self._entries.get(entry_id) is not entry or self._revision(entry_id) != revision:
            raise KeyError(REQUEST_EXPIRED)
        if entry_id in self.pending:
            return {"entry_id": entry_id, "queued": True}
        if entry.answer.detail_html:
            return {"entry_id": entry_id, "detail_html": entry.answer.detail_html, "cached": True}
        if refusal is not None:
            raise refusal
        self.pending.add(entry_id)
        self._enqueue(
            DetailJob(
                entry_id, revision, subject.language, subject.word, subject.context, subject.shape
            ),
        )
        return {"entry_id": entry_id, "queued": True}

    def _target(
        self,
        entry_id: str,
        restored: DetailSubject | None,
        locale: str,
    ) -> tuple[Entry, DetailSubject]:
        # What this process holds wins, being what the card was made from; the page's
        # copy stands in only for an entry the process no longer has.
        if entry_id in self._restored:
            return self._entries[entry_id], self._restored[entry_id]
        if restored is not None and entry_id not in self._entries:
            return self._restore(entry_id, restored), restored
        entry, state = self._active_control(entry_id)
        if entry.answer.shape is None:
            raise BackendError(message("entry.no_detail", locale))
        word = entry.word if entry.answer.shape == "text" else state.headword
        return entry, DetailSubject(state.language, word, state.context, entry.answer.shape)

    def _restore(self, entry_id: str, subject: DetailSubject) -> Entry:
        # It carries the article and nothing else: with no control state behind it,
        # every control that would touch the card still answers that it expired.
        entry = Entry(
            entry_id=entry_id,
            lang=subject.language.code,
            word=subject.word,
            context=subject.context,
            language=subject.language.name,
            answer=Answer(action=RESTORED_ACTION, shape=subject.shape),
        )
        self._restored[entry_id] = subject
        self._register(entry)
        return entry

    async def run(self, job: DetailJob) -> None:
        try:
            await self._write(job)
        finally:
            self.pending.discard(job.entry_id)

    async def _write(self, job: DetailJob) -> None:
        entry = self._entries.get(job.entry_id)
        if entry is None or self._cascade is None or not self._is_current(job):
            return
        answer = entry.answer
        raw = ""
        if job.shape == "text":
            prompt = build_deep_translation_prompt(job.language, job.word, self._target_lang)
        else:
            prompt = build_extended_prompt(
                job.language,
                job.word,
                self._target_lang,
                context=job.context,
            )
        try:
            completion = self._cascade.stream_paid(
                prompt,
                job.language,
                trace_id=f"{job.entry_id}-detail",
                detail=True,
            )
            async with aclosing(completion):
                async for delta in completion:
                    if not self._is_current(job):
                        return
                    raw += delta
                    answer.detail_html = sanitize_html(visible_analysis(raw))
                    answer.detail_model = getattr(completion, "llm_name", None)
                    await self._events.publish("detail", _detail_event(entry, streaming=True))
            if not self._is_current(job):
                return
            # The text arrives in pieces, so only this says the call is over: without it
            # the reader would lose the progress strip at the first piece of ten seconds.
            await self._events.publish("detail", _detail_event(entry))
        except BackendError as exc:
            await self._fail(job, entry, told_to_the_page(exc))
        except Exception:
            # Only an event ends the strip and the live dot, so a failure that is not the
            # backend's own has to send one too: the reader would otherwise sit in front
            # of a call that stopped running until the page is reloaded.
            await self._fail(job, entry, DETAIL_FAILED_CODE)
            raise

    async def _fail(self, job: DetailJob, entry: Entry, error: str) -> None:
        if not self._is_current(job):
            return
        entry.answer.detail_html = ""
        entry.answer.detail_model = None
        await self._events.publish("detail", _detail_event(entry, error=error))

    def _is_current(self, job: DetailJob) -> bool:
        return self._revision(job.entry_id) == job.revision

    def _revision(self, entry_id: str) -> int:
        return self._revisions.get(entry_id, 0)


def _detail_event(
    entry: Entry,
    *,
    streaming: bool = False,
    error: str | None = None,
) -> dict[str, object]:
    """What every page is told of the article: a piece of it, its end, or why it failed."""
    if error is not None:
        return {"entry_id": entry.entry_id, "error": error}
    told = {
        "entry_id": entry.entry_id,
        "text": entry.answer.detail_html,
        "model": entry.answer.detail_model,
    }
    return {**told, "streaming": True} if streaming else told
