"""What an answer that has been read decides: what is shown of it, what it is about and
which chips it offers."""

import unicodedata

from echo_words.card import (
    Meaning,
    ParsedAnswer,
    ParsedText,
    ParsedUnit,
    joined_translations,
    same_wording,
)
from echo_words.jobs import Job
from echo_words.languages import MAX_CONTEXT_LENGTH, split_words
from echo_words.prompt import CARD_DELIMITER
from echo_words.segments import Segment, display_text


def visible_analysis(raw: str) -> str:
    """Hide the card payload and every partial delimiter from display."""
    delimiter_at = raw.find(CARD_DELIMITER)
    if delimiter_at >= 0:
        return raw[:delimiter_at]
    for length in range(min(len(raw), len(CARD_DELIMITER) - 1), 0, -1):
        if raw.endswith(CARD_DELIMITER[:length]):
            return raw[:-length]
    return raw


def suggestion_from(parsed: ParsedAnswer | None) -> str | None:
    return parsed.suggestion if isinstance(parsed, ParsedUnit) else None


def segments_for(
    parsed: ParsedAnswer | None,
    job: Job,
) -> tuple[list[Segment], str | None]:
    if job.equivalents:
        # Ahead of anything the answer holds, and kept when there is no answer to show:
        # each is another word for what was typed, judged afresh when it is tapped.
        return list(job.equivalents), "equivalents"
    if isinstance(parsed, ParsedText):
        return parsed.segments, "text"
    if not isinstance(parsed, ParsedUnit):
        return [], None
    if job.intent == "unit" or len(split_words(job.word)) == 1:
        return _sense_segments(parsed), "senses"
    if parsed.segments:
        return parsed.segments, "expression"
    return _sense_segments(parsed), "senses"


def _sense_segments(parsed: ParsedUnit) -> list[Segment]:
    """Offer every sense, including the one just carded, with its own example context."""
    return [
        Segment(
            label=parsed.note.word,
            reason=joined_translations(meaning.translations),
            context=_sense_sentence(meaning),
        )
        for meaning in parsed.note.meanings
    ]


def _sense_sentence(meaning: Meaning) -> str:
    """The sentence a tap submits as its context, or nothing beyond the context bound.

    Cutting one to length would card a mangled sentence forever; a chip without a
    sentence still reaches the deck, as an ordinary bare submission of the word.
    """
    for example in meaning.examples:
        text = display_text(example.text, None)
        if text and len(text) <= MAX_CONTEXT_LENGTH:
            return text
    return ""


def analysed_as(job: Job, parsed: ParsedAnswer | None) -> str | None:
    """The wording the entry is about, when the answer called it a correction of what
    was typed.

    Comparing the two spellings is not how this is decided. That comparison announced a
    normalisation as though it were an event — a German noun submitted with its article
    is the same word, and an inflected form given its lemma is the answer doing its job
    — so it fired on almost every submission and stopped being read, which is the one
    thing a notice like this cannot afford. Whether the reader typed something other
    than what they are reading about is the answer's judgement, and it makes it in
    ``word_relation``.
    """
    if not declares_a_typo(parsed) or not isinstance(parsed, ParsedUnit):
        return None
    # The spellings are still compared, but only to keep the notice from reading
    # "X instead of X": an answer that calls a wording misspelled and then heads
    # itself with that same wording has announced nothing.
    if same_wording(parsed.note.word, parsed.typed, job.language):
        return None
    return parsed.note.word


def corrected_headword(parsed: ParsedAnswer | None, job: Job) -> str | None:
    """The second wording a note would carry, where the answer replaced the submission.

    None where it declared a misspelling and still headed itself with the submission:
    there is no second wording to ask about, and asking the same question twice would
    let a re-roll of it overturn the answer the first call already gave.
    """
    if not isinstance(parsed, ParsedUnit) or parsed.word_relation != "typo":
        return None
    word = parsed.note.word
    if same_wording(word, parsed.typed, job.language):
        return None
    return word


def declares_a_typo(parsed: ParsedAnswer | None) -> bool:
    return isinstance(parsed, ParsedUnit) and parsed.word_relation == "typo"


def kept_the_misspelling(job: Job, parsed: ParsedUnit) -> bool:
    # Folded exactly as the relation itself was decided: a headword the parser called
    # a different spelling is one, and a headword it called the same wording is the
    # submission however its case or script is written.
    return (
        declares_a_typo(parsed)
        and parsed.suggestion is not None
        and same_wording(parsed.note.word, parsed.typed, job.language)
    )


def reads_another_word(read_as: str, typed: str) -> bool:
    """Whether the lookup read the typed wording as a different one: its dictionary
    form, or the word a slip was meant to be."""
    return bool(read_as) and _folded(read_as) != _folded(typed)


def _folded(text: str) -> str:
    return unicodedata.normalize("NFC", text).casefold()


def same_text(left: str, right: str) -> bool:
    """Compare already-normalized identities without folding meaningful case."""
    return unicodedata.normalize("NFC", left) == unicodedata.normalize("NFC", right)
