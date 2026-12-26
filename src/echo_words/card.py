"""What an answer says once it has been read: a unit's note and its senses, or a text's units."""

from dataclasses import dataclass
from typing import Literal

from echo_words.segments import Segment

type AnswerKind = Literal["unit", "text"]
type WordRelation = Literal["same", "morphology", "typo"]


@dataclass(frozen=True)
class Example:
    text: str
    translation: str
    highlighted: str
    gapped: str
    marked_by_answer: bool = False


@dataclass(frozen=True)
class Meaning:
    label: str
    translations: list[str]
    examples: list[Example]
    # The sense as a learners' dictionary cites it, `der Hund`, where that is not the
    # headword alone; only the card prints it.
    citation: str | None = None


def joined_translations(translations: list[str]) -> str:
    """The translations on one line, parted by semicolons where one of them holds a comma
    (`нет, спасибо; спасибо, не надо`), so that comma never reads as a separator."""
    separator = "; " if any("," in translation for translation in translations) else ", "
    return separator.join(translations)


@dataclass(frozen=True)
class Note:
    word: str
    meanings: list[Meaning]
    sense: int = 0

    @property
    def meaning(self) -> Meaning:
        return self.meanings[self.sense]

    @property
    def card_word(self) -> str:
        """The headword as the card prints it; spelling, attestation, chips and audio stay
        about the bare headword."""
        return self.meaning.citation or self.word


@dataclass(frozen=True)
class ParsedUnit:
    kind: Literal["unit"]
    note: Note
    word_relation: WordRelation
    suggestion: str | None
    segments: list[Segment]
    # The submission as the answer is compared with it: an article typed before a noun is
    # the reader's guess at its gender, which the card answers, not a spelling to judge.
    typed: str


@dataclass(frozen=True)
class ParsedText:
    kind: Literal["text"]
    segments: list[Segment]


type ParsedAnswer = ParsedUnit | ParsedText
