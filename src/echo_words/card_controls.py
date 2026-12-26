"""What the reader can do to a finished entry's card."""

from collections.abc import Awaitable, Callable

from echo_words.anki import CardStore
from echo_words.backend import PaidRefusal
from echo_words.broker import BackendError
from echo_words.events import EventHub
from echo_words.history import Entry
from echo_words.i18n import DEFAULT_LOCALE, message
from echo_words.jobs import CARD_FAILED_STATUS, DELETED_STATUS, ActiveControl


class CardControls:
    def __init__(
        self,
        *,
        anki: CardStore | None,
        events: EventHub,
        active_control: ActiveControl,
        paid_refusal: PaidRefusal,
        enqueue: Callable[..., Awaitable[Entry]],
    ) -> None:
        self._anki = anki
        self._events = events
        self._active_control = active_control
        self._paid_refusal = paid_refusal
        self._enqueue = enqueue

    async def rebuild(self, entry_id: str, *, locale: str = DEFAULT_LOCALE) -> Entry:
        """The paid model asked for the same word again — to rebuild a card that exists,
        or to make one where the pool's payload could not."""
        entry, state = self._active_control(entry_id)
        # An entry whose card failed has no shape and no note, and is exactly the case
        # this is for: the answer was refused a card, and the reader is buying another.
        failed = entry.answer.card_status == CARD_FAILED_STATUS
        if not failed and entry.answer.shape != "unit":
            raise BackendError(message("text.no_rebuild", locale))
        if not failed and (entry.answer.action != "added" or state.note_id is None):
            raise BackendError(message("card.no_rebuild", locale))
        refusal = await self._paid_refusal(state.language)
        if refusal is not None:
            raise BackendError(refusal)
        return await self._enqueue(
            state.language,
            state.headword,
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
            equivalents=state.equivalents,
        )

    async def switch(self, entry_id: str) -> Entry:
        entry, state = self._active_control(entry_id)
        if not state.suggestion:
            raise ValueError("no correction is available")
        reverting = state.shown_spelling.casefold() != state.input_word.casefold()
        target = state.input_word if reverting else state.suggestion
        return await self._enqueue(
            state.language,
            target,
            state.lookup_only,
            intent="unit",
            context=state.context,
            reuse_entry=entry.entry_id,
            kind="switch",
            equivalents=state.equivalents,
        )

    async def delete(self, entry_id: str, *, locale: str = DEFAULT_LOCALE) -> str:
        """Remove this entry's own note from Anki, leaving its analysis on the screen."""
        entry, state = self._active_control(entry_id)
        note_id = state.note_id
        if note_id is None or self._anki is None:
            # Refused rather than passed over in silence: the note may have gone from
            # Anki itself, and a button that answers a confirmed deletion with nothing
            # leaves the reader unable to tell which.
            raise BackendError(message("card.no_delete", locale))
        # The collection answers for its own media. The app's cached recording is
        # addressed by its text and shared with every entry for that wording, so it is
        # not this note's to take: the word stays audible on the screen.
        answer = entry.answer
        await self._anki.remove_note(note_id, state.media_filename)
        word = state.headword
        if state.note_id == note_id:
            state.note_id = None
            state.media_filename = None
        if entry.answer is not answer:
            await self._correct_overtaking(entry)
            return word
        answer.card_status = DELETED_STATUS
        answer.card_kinds = []
        answer.card_error = None
        answer.card_kept = False
        answer.no_card_audio = False
        answer.not_in_references = False
        answer.usage_search_url = None
        # Only what the deletion changed: the whole answer could overwrite a newer part.
        await self._events.publish(
            "done",
            {
                "entry_id": entry.entry_id,
                "card_status": answer.card_status,
                "card_kinds": answer.card_kinds,
                "card_error": answer.card_error,
                "card_kept": answer.card_kept,
                "no_card_audio": answer.no_card_audio,
                "not_in_references": answer.not_in_references,
                "usage_search_url": answer.usage_search_url,
                "audio_url": answer.audio_url,
            },
        )
        return word

    async def _correct_overtaking(self, entry: Entry) -> None:
        """A run that began while the removal waited says what it stored itself; only its
        word that the old card was kept is no longer true."""
        answer = entry.answer
        if not answer.card_kept:
            return
        answer.card_kept = False
        # A run still finishing tells the page its whole answer itself, and this event
        # would call it finished.
        if answer.status != "pending":
            await self._events.publish("done", {"entry_id": entry.entry_id, "card_kept": False})
