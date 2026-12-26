"""The work the queue carries and what one piece of it leaves behind."""

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from echo_words.card import AnswerKind
from echo_words.history import Entry
from echo_words.languages import Language
from echo_words.segments import Segment
from echo_words.wording import unit_wording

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
# Each is its own action too, so the counter does not take it for a lookup.
REVERSE_NOT_A_WORD_STATUS = "reverse_not_a_word"
FOREIGN_STATUS = "foreign"

JobKind = Literal["submit", "rebuild", "switch"]


class RequestExpiredError(Exception):
    """The entry a control names is gone, or has nothing finished to act on."""

    def __init__(self) -> None:
        super().__init__("request expired")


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


QueueJob = Job | DetailJob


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

    @property
    def headword(self) -> str:
        """The wording the entry's note is about, or would be if it had one."""
        return self.carded_word or self.shown_spelling


# The entry whose card a control acts on, with what the control needs to know of it.
ActiveControl = Callable[[str], tuple[Entry, ControlState]]


@dataclass(frozen=True)
class StoreResult:
    status: str
    action: str
    note_id: int | None = None
    media_filename: str | None = None
    error: str | None = None
    kinds: tuple[str, ...] = ()
    # Nothing was stored, and the note this run would have replaced still stands.
    kept_previous: bool = False
