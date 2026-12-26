"""Which of the reader's languages typed input is in, and where that sends it."""

from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from typing import Literal

from echo_words.answer_parser import ReverseAnswer, parse_submission_language
from echo_words.answer_reading import reads_another_word
from echo_words.attestation import Attestation, refuses
from echo_words.events import EventHub
from echo_words.history import Answer, Entry
from echo_words.jobs import Job
from echo_words.languages import Language
from echo_words.reverse_lookup import ReverseLookup
from echo_words.segments import Segment
from echo_words.wording import plain_unit, split_words, validate_text, validate_word

# To the reader of a Serbian tab these are the same language, and a model names a word
# they all spell alike by any of them.
_READ_AS_TAB = {"hr": "sr", "bs": "sr", "sh": "sr"}

Tabs = Callable[[], Mapping[str, Language]]


@dataclass(frozen=True)
class LineRoute:
    """Where the language an answer names sends typed input: on as another job, out as
    a language no tab teaches, or nowhere."""

    job: Job | None = None
    foreign: str | None = None
    # The reverse lookup was asked and found no target word, so it is not offered again.
    reverse_refused: bool = False


_STAYS = LineRoute()


class LanguageRouter:
    """Turns a submission into the one it should have been, or leaves it where it is."""

    def __init__(
        self,
        reverse_lookup: ReverseLookup,
        *,
        target_lang: str,
        languages: Tabs,
        events: EventHub,
        is_current: Callable[[Job], bool],
    ) -> None:
        self._reverse_lookup = reverse_lookup
        self._target_lang = target_lang
        # Read on every use: the editor replaces the table while the app runs.
        self._languages = languages
        self._events = events
        self._is_current = is_current

    async def reverse(self, job: Job, entry: Entry, *, bought: bool) -> LineRoute | None:
        """Where the reverse lookup sends the input, or None when no model answered it."""
        answer = await self._reverse_lookup.answer(job, bought=bought)
        if answer is None or not self._is_current(job):
            return None
        if answer.verdict == "not_a_word":
            return LineRoute(reverse_refused=True)
        return LineRoute(job=await self._reversed(job, entry, answer))

    async def route(
        self,
        job: Job,
        entry: Entry,
        raw: str,
        attestation: Attestation,
    ) -> LineRoute:
        """Where the language the answer names sends what the reader typed."""
        if not job.typed:
            return _STAYS
        named = parse_submission_language(raw, job.language, self._target_lang)
        if named == "source":
            return _STAYS
        if named == "target":
            return await self._target_reading(job, entry, attestation)
        tabs = self._languages()
        tab = tabs.get(named) or tabs.get(_READ_AS_TAB.get(named, ""))
        if tab is None:
            return LineRoute(foreign=named)
        if tab.code == job.language.code or _tab_refuses(job, tab):
            return _STAYS
        return LineRoute(job=await self._moved(job, entry, tab))

    async def _target_reading(
        self,
        job: Job,
        entry: Entry,
        attestation: Attestation,
    ) -> LineRoute:
        """The reverse lookup of input the answer names the target's, as the last resort.

        A wrong reverse throws away the word the reader wanted and a missed one costs
        them a tap, so the answer in hand stands unless the lookup finds a target word.
        """
        if not job.shared_script:
            return _STAYS
        # The line alone takes a rare word of the tab spelled like a common target word
        # for the target's, so a single word also needs the judgement to refuse it.
        if job.intent == "unit" and not refuses(await attestation.result()):
            return _STAYS
        return await self.reverse(job, entry, bought=False) or _STAYS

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
            read_as = answer.read_as if reads_another_word(answer.read_as, typed) else None
        intent: Literal["unit"] | None = "unit" if single else None
        entry.word = word
        entry.typed_word = typed
        entry.read_as = read_as
        entry.context = context
        entry.answer = Answer()
        await self._events.publish(
            "reset",
            entry.answer_event(
                word=word,
                typed_word=typed,
                read_as=read_as,
                context=context,
                # What a retry sends from here on: the wording found, as the chip or
                # the text it now is, and no longer what was typed.
                requested_shape=intent,
            ),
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

    async def _moved(self, job: Job, entry: Entry, tab: Language) -> Job:
        """The same input as a submission to the tab whose language it is written in."""
        entry.lang = tab.code
        entry.language = tab.name
        entry.answer = Answer()
        await self._events.publish("moved", entry.answer_event(lang=tab.code, language=tab.name))
        # Asked once: the tab it lands on answers by its own rules and is not read again.
        return replace(job, language=tab, typed=False, shared_script=False, offers_reverse=False)


def _tab_refuses(job: Job, tab: Language) -> bool:
    check = validate_word if job.intent == "unit" else validate_text
    return check(job.word, tab) is not None
