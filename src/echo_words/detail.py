"""The deeper article: a second answer to a finished entry, from a paid model of its own."""

from collections.abc import Awaitable, Callable, Mapping
from contextlib import aclosing

from echo_words.answer_reading import visible_analysis
from echo_words.backend import Cascade, PaidRefusal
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
        enqueue: Callable[[DetailJob], Awaitable[None]],
    ) -> None:
        self.cascade = cascade
        self.target_lang = target_lang
        self.events = events
        self._entries = entries
        self._active_control = active_control
        self._register = register
        self._paid_refusal = paid_refusal
        self._enqueue = enqueue
        self.pending: set[str] = set()
        self._detail_revisions: dict[str, int] = {}
        self._restored_details: dict[str, DetailSubject] = {}

    def begin(self, entry_id: str) -> None:
        self._detail_revisions[entry_id] = 0

    def supersede(self, entry_id: str) -> None:
        """The entry is about another word from here, so an article asked for is not its."""
        self._detail_revisions[entry_id] += 1

    def forget(self, entry_id: str) -> None:
        self._detail_revisions.pop(entry_id, None)
        self.pending.discard(entry_id)
        self._restored_details.pop(entry_id, None)

    async def request(
        self,
        entry_id: str,
        *,
        locale: str = DEFAULT_LOCALE,
        restored: DetailSubject | None = None,
    ) -> dict[str, object]:
        entry, subject = self._detail_target(entry_id, restored, locale)
        if entry_id in self.pending:
            return {"entry_id": entry_id, "queued": True}
        if entry.answer.detail_html:
            return {"entry_id": entry_id, "detail_html": entry.answer.detail_html, "cached": True}
        revision = self._detail_revisions[entry_id]
        refusal = await self._paid_refusal(subject.language, detail=True)
        # Availability refresh yields, so another request may have queued or finished it.
        if self._detail_revisions.get(entry_id) != revision:
            raise KeyError(REQUEST_EXPIRED)
        if entry_id in self.pending:
            return {"entry_id": entry_id, "queued": True}
        if entry.answer.detail_html:
            return {"entry_id": entry_id, "detail_html": entry.answer.detail_html, "cached": True}
        if refusal is not None:
            raise BackendError(refusal)
        self.pending.add(entry_id)
        await self._enqueue(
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
        if entry.answer.shape is None:
            raise BackendError(message("entry.no_detail", locale))
        word = entry.word if entry.answer.shape == "text" else state.headword
        return entry, DetailSubject(state.language, word, state.context, entry.answer.shape)

    def _restore_for_detail(self, entry_id: str, subject: DetailSubject) -> Entry:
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
        self._restored_details[entry_id] = subject
        self._register(entry)
        return entry

    async def run(self, job: DetailJob) -> None:
        entry = self._entries.get(job.entry_id)
        if entry is None or self.cascade is None or not self._is_detail_current(job):
            self.pending.discard(job.entry_id)
            return
        answer = entry.answer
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
                    answer.detail_html = sanitize_html(visible_analysis(raw))
                    answer.detail_model = getattr(completion, "llm_name", None)
                    await self.events.publish(
                        "detail",
                        {
                            "entry_id": entry.entry_id,
                            "text": answer.detail_html,
                            "model": answer.detail_model,
                            "streaming": True,
                        },
                    )
            if not self._is_detail_current(job):
                return
            # The text arrives in pieces, so only this says the call is over: without it
            # the reader would lose the progress strip at the first piece of ten seconds.
            await self.events.publish(
                "detail",
                {
                    "entry_id": entry.entry_id,
                    "text": answer.detail_html,
                    "model": answer.detail_model,
                },
            )
        except BackendError as exc:
            if not self._is_detail_current(job):
                return
            answer.detail_html = ""
            answer.detail_model = None
            await self.events.publish(
                "detail",
                {"entry_id": entry.entry_id, "error": str(exc)},
            )
        except Exception:
            # Only an event ends the strip and the live dot, so a failure that is not the
            # backend's own has to send one too: the reader would otherwise sit in front
            # of a call that stopped running until the page is reloaded.
            if self._is_detail_current(job):
                answer.detail_html = ""
                answer.detail_model = None
                await self.events.publish(
                    "detail",
                    {"entry_id": entry.entry_id, "error": DETAIL_FAILED_CODE},
                )
            raise
        finally:
            self.pending.discard(job.entry_id)

    def _is_detail_current(self, job: DetailJob) -> bool:
        return self._detail_revisions.get(job.entry_id) == job.revision
