"""Restart-ephemeral word history and counters."""

from collections import Counter, deque
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from itertools import islice
from typing import Literal

from echo_words.card import AnswerKind
from echo_words.spellings import TextMatch

type SegmentKind = Literal["text", "expression", "senses", "equivalents"]


@dataclass
class Answer:
    """Everything one run of an entry produces, and the only definition of it."""

    action: str = "pending"
    text: str = ""
    audio_file: str | None = None
    context_audio_file: str | None = None
    suggestion: str | None = None
    shown_spelling: str = ""
    detail_html: str = ""
    # The deeper article is a second answer from a second model, and it is signed by
    # the model that wrote it rather than by the one that wrote the analysis above it.
    detail_model: str | None = None
    shape: AnswerKind | None = None
    segments: list[dict] = field(default_factory=list)
    segment_kind: SegmentKind | None = None
    carded_sense: int | None = None
    card_status: str | None = None
    card_kinds: list[str] = field(default_factory=list)
    card_error: str | None = None
    no_audio: bool = False
    no_card_audio: bool = False
    # This answer stored nothing, and the note the entry already had still stands.
    card_kept: bool = False
    # The wording the entry is about when it is not the wording submitted, so the
    # reader is told which word they are reading about. Named apart from the
    # pipeline's own carded_word, which is the headword a rebuild reuses audio for.
    analysed_as: str | None = None
    # That wording as its card prints it, a noun with its article; the notice
    # names this, while a question about the entry is asked about the lemma.
    analysed_as_card: str | None = None
    # Whether the answer called that difference a misspelling, which decides whether
    # the entry says "looks like a typo" or merely names the word it is about.
    typo_suspected: bool = False
    # The entry shows a spelling other than the one submitted, so the offer beside
    # it points back rather than forward.
    showing_other_spelling: bool = False
    # No reference work outside the models has the wording this note carries: no wiki
    # documents it and the encyclopedia never writes it. Said rather than acted on.
    not_in_references: bool = False
    # Where the reader sees the search that came back empty, so the claim is checkable.
    usage_search_url: str | None = None
    error: str | None = None
    model: str | None = None
    # The wording the deeper article asks about, kept by the page so that it can still
    # ask after a restart has emptied the server.
    detail_word: str | None = None
    # The analysis reads and only the card behind it failed. Whether to spend a paid
    # call on a second opinion is the reader's decision, so the entry offers it.
    paid_answer_available: bool = False
    # The tab's language refused the typed word, so it may be a target word instead.
    reverse_offered: bool = False
    word_choices: list[str] = field(default_factory=list)
    text_matches: list[TextMatch] = field(default_factory=list)
    # The code of the language the answer says the input is in, when no tab teaches it.
    foreign_language: str | None = None

    @property
    def audio_url(self) -> str | None:
        return f"/api/audio/{self.audio_file}" if self.audio_file else None

    @property
    def context_audio_url(self) -> str | None:
        return f"/api/audio/{self.context_audio_file}" if self.context_audio_file else None

    @property
    def status(self) -> str:
        if self.action == "pending":
            return "pending"
        if self.error:
            return "error"
        return "done"

    def rebuilding(self) -> "Answer":
        """What a rebuild starts from. It asks again about the same word, so the
        recordings and the deeper article the reader already has still belong to it."""
        return Answer(
            audio_file=self.audio_file,
            context_audio_file=self.context_audio_file,
            detail_html=self.detail_html,
            detail_model=self.detail_model,
        )

    def public(self) -> dict[str, object]:
        """The answer as every page is told it, live or recovered."""
        value = asdict(self)
        # The page is given where to play a recording, never the name of its file.
        del value["audio_file"], value["context_audio_file"]
        value["audio_url"] = self.audio_url
        value["context_audio_url"] = self.context_audio_url
        value["status"] = self.status
        return value


@dataclass
class Entry:
    """One submission: what it is about, and the answer its latest run has given."""

    entry_id: str
    lang: str
    word: str
    context: str = ""
    created_at: datetime = field(default_factory=lambda: datetime.now(tz=UTC))
    language: str = ""
    lookup_only: bool = False
    # What the reader typed in the target language, when the entry is about the source
    # word found for it; and the target word it was read as, where that is another one.
    typed_word: str | None = None
    read_as: str | None = None
    answer: Answer = field(default_factory=Answer)

    def public(self) -> dict[str, object]:
        """One flat record: the page never sees that the answer is kept apart."""
        value = asdict(self)
        del value["answer"]
        value["created_at"] = self.created_at.isoformat()
        return {**value, **self.answer.public()}

    def answer_event(self, **about: object) -> dict[str, object]:
        """The whole answer for every page, with whatever changed in what it is about."""
        return {"entry_id": self.entry_id, **about, **self.answer.public()}


class History:
    """A bounded insertion-ordered registry whose entries retain object identity."""

    def __init__(self, limit: int = 50) -> None:
        self.limit = limit
        self.entries: dict[str, Entry] = {}
        self.order: deque[str] = deque()
        self.counters: dict[str, Counter[str]] = {}
        self._work: Counter[str] = Counter()

    def add(self, entry: Entry) -> None:
        if entry.entry_id not in self.entries:
            self.order.append(entry.entry_id)
        self.entries[entry.entry_id] = entry
        # Its own work is queued next, so it must outlive its arrival in a full history.
        self._trim(arriving=entry.entry_id)

    def begin_work(self, entry_id: str) -> None:
        """Hold the entry from the moment a job of any kind is queued for it."""
        self._work[entry_id] += 1

    def end_work(self, entry_id: str) -> None:
        """Let go of one job, however it ended; the bound is enforced again from here."""
        self._work[entry_id] -= 1
        if not self._work[entry_id]:
            del self._work[entry_id]
        self._trim()

    def get(self, entry_id: str) -> Entry | None:
        return self.entries.get(entry_id)

    def recent(self, limit: int = 20) -> list[dict[str, object]]:
        ids = list(reversed(self.order))[:limit]
        return [self.entries[entry_id].public() for entry_id in ids]

    def bump(self, lang: str, action: str) -> None:
        if action != "lookup":
            return
        self.counters.setdefault(lang, Counter())[action] += 1

    def counts(self, lang: str) -> dict[str, int]:
        counter = self.counters.get(lang, Counter())
        return {"lookup_only": counter["lookup"]}

    def _trim(self, arriving: str | None = None) -> None:
        """Bound each language on its own, evicting its oldest entries nothing works on."""
        by_lang: dict[str, list[str]] = {}
        for entry_id in self.order:
            by_lang.setdefault(self.entries[entry_id].lang, []).append(entry_id)
        for ids in by_lang.values():
            idle = (
                entry_id for entry_id in ids if entry_id not in self._work and entry_id != arriving
            )
            for expired in islice(idle, max(len(ids) - self.limit, 0)):
                self.order.remove(expired)
                self.entries.pop(expired, None)
