"""Reading what a model answered: the card block, the verdicts and the reverse lookup."""

import json
import logging
import os
import re
import unicodedata
from dataclasses import dataclass
from typing import Any, Literal

from echo_words.card import ParsedAnswer
from echo_words.card_parser import CardParseError, decoded_payload, parse_answer_payload
from echo_words.example_forms import context_sentence_forms
from echo_words.language_catalog import catalog_language_named
from echo_words.languages import DEFAULT_TARGET_LANGUAGE, Language
from echo_words.scripts import fold_for_match, sentence_is_source_language
from echo_words.wording import MAX_CONTEXT_LENGTH, plain_unit, validate_text, validate_word

CARD_DELIMITER = "===CARD==="
PAYLOAD_LOG_LIMIT = 2000
MAX_COMPLETE_ANSWER_CHARS = 16_000
# A reverse lookup is a handful of chips, and the first is the one carded.
MAX_EQUIVALENTS = 6
_WORD_TOKEN = re.compile(r"[^\W\d_]+", re.UNICODE)
# A model can drop a string value's opening quote («"example": Potpisali su…"»), and
# asked again it drops it again.
_UNQUOTED_VALUE = re.compile(r'(":\s*)(?!true\b|false\b|null\b)(?=[^\W\d_])')
# Or delimit one with the quotes its sentence would be printed in («"example": „…”»).
_TYPOGRAPHIC_VALUE = re.compile(r'(":\s*)[„“]([^"„“”\n]*)[”“]')

logger = logging.getLogger(__name__)

_LANGUAGE_CODE = re.compile(r"[a-z]{2}")


@dataclass(frozen=True)
class Verdict:
    """The standalone judgement on whether the submitted wording is used at all.

    The prompt also asks where it is used: naming a register or period is what makes
    the judgement concrete rather than a guess. Nothing here reads that answer back,
    so it is not kept.
    """

    used: bool


def parse_attestation(raw: str) -> Verdict | None:
    """Read the judgement, which is one bare JSON object and nothing else."""
    value = json_object(raw)
    used = value.get("used") if value is not None else None
    return Verdict(used) if isinstance(used, bool) else None


type ReverseVerdict = Literal["word", "not_a_word", "sentence"]
_REVERSE_VERDICTS = frozenset({"word", "not_a_word", "sentence"})


@dataclass(frozen=True)
class Equivalent:
    """A source-language word for the target-language wording, and the sentence
    using it in its meaning — empty where the card could not have used that sentence."""

    word: str
    example: str


@dataclass(frozen=True)
class ReverseAnswer:
    verdict: ReverseVerdict
    read_as: str
    equivalents: tuple[Equivalent, ...]
    translation: str = ""


def parse_reverse(
    raw: str,
    language: Language,
    target: str = DEFAULT_TARGET_LANGUAGE,
) -> ReverseAnswer | None:
    """Read the reverse lookup, or None when it carries no verdict or no usable word.

    An equivalent the source language would refuse is dropped, and an example the card
    could not use is dropped from its equivalent: either costs a chip or a sentence,
    never the answer.
    """
    value = json_object(raw)
    verdict = value.get("verdict") if value is not None else None
    if value is None or verdict not in _REVERSE_VERDICTS:
        return None
    if verdict == "sentence":
        translation = value.get("translation")
        text = _plain(translation) if isinstance(translation, str) else ""
        # The translation becomes the source-language submission, so it must be one.
        if not text or validate_text(text, language) is not None:
            return None
        return ReverseAnswer("sentence", "", (), text)
    if verdict != "word":
        return ReverseAnswer(verdict, "", ())
    equivalents = _equivalents(value.get("equivalents"), language, target)
    if not equivalents:
        return None
    read_as = value.get("read_as")
    return ReverseAnswer(
        "word",
        _plain(read_as) if isinstance(read_as, str) else "",
        equivalents,
    )


def reverse_example_issue(
    example: str,
    form: str,
    word: str,
    language: Language,
    target: str = DEFAULT_TARGET_LANGUAGE,
) -> str | None:
    """Why the card could not use this sentence as its front, or None when it could.

    It is the card's own test: a sentence the card cannot mark the word in would fail
    the card later, and a whole-word comparison would refuse every inflected example.
    """
    if not example:
        return "missing"
    if len(example) > MAX_CONTEXT_LENGTH:
        return "too_long"
    if validate_text(example, language) is not None:
        return "script"
    if not sentence_is_source_language(example, language, target):
        return "letters"
    related = bool(form) and _spells_the_word(form, word, language)
    marked = context_sentence_forms(example, form, language, target) if related else None
    if marked is None:
        marked = context_sentence_forms(example, word, language, target)
    if marked is not None:
        return None
    return "unrelated" if form and not related else "form"


def _headword_case(word: str, form: str, example: str) -> str:
    """The headword in the letter case its own sentence writes it in, where that shows.

    Asked for a word as a dictionary heads it, answers come back in dictionary
    typography — all capitals, or every headword capitalised — and with German nouns
    lowered; a single word standing mid-sentence shows the case the language gives it.
    """
    if word.isupper() and len(word) > 1:
        word = word.lower()
    if len(word.split()) > 1:
        return word
    tokens = [match.group() for match in _WORD_TOKEN.finditer(example)]
    wanted = (form or word).casefold()
    position = next(
        (index for index, token in enumerate(tokens) if token.casefold() == wanted),
        None,
    )
    if position is None:
        return word
    if position == 0:
        # Opening the sentence hides the case. A form the answer copied in lower case
        # shows it; one in capitals may only have copied the sentence's first letter.
        lowered = form[:1].islower() and form.casefold() == word.casefold()
        return form if lowered else word
    spelled = tokens[position]
    if spelled.casefold() == word.casefold():
        return spelled
    first = word[0].upper() if spelled[0].isupper() else word[0].lower()
    return first + word[1:]


def _spells_the_word(form: str, word: str, language: Language) -> bool:
    """Whether every token of the form is a form of some token of the word.

    A sentence written around another word would be marked at that word, so the form
    has to share a stem with its word; only suppletive forms (went for go) fail this.
    """
    stems = [_stem_fold(token, language) for token in _WORD_TOKEN.findall(word)]
    return bool(stems) and all(
        any(_shares_a_stem(_stem_fold(token, language), stem) for stem in stems)
        for token in _WORD_TOKEN.findall(form)
    )


def _stem_fold(token: str, language: Language) -> str:
    decomposed = unicodedata.normalize("NFD", fold_for_match(token, language))
    return "".join(char for char in decomposed if not unicodedata.combining(char))


def _shares_a_stem(token: str, stem: str) -> bool:
    # Compared from any point of the word's token, so a separated particle (stehe ...
    # auf for aufstehen) matches; a vowel change of one letter (gave, give) passes too.
    shorter = min(len(token), len(stem))
    wanted = min(max(3, shorter - 2), shorter)
    longest = max(len(os.path.commonprefix((token, stem[offset:]))) for offset in range(len(stem)))
    return longest >= wanted or _within_one_edit(token, stem)


def _within_one_edit(first: str, second: str) -> bool:
    if abs(len(first) - len(second)) > 1:
        return False
    if len(first) == len(second):
        return sum(a != b for a, b in zip(first, second, strict=True)) <= 1
    longer, shorter = (first, second) if len(first) > len(second) else (second, first)
    return any(longer[:index] + longer[index + 1 :] == shorter for index in range(len(longer)))


def _equivalents(value: Any, language: Language, target: str) -> tuple[Equivalent, ...]:
    if not isinstance(value, list):
        return ()
    kept: list[Equivalent] = []
    seen: set[str] = set()
    for item in value:
        if not isinstance(item, dict):
            continue
        word = plain_unit(_plain(item.get("word")))
        folded = fold_for_match(word, language)
        if validate_word(word, language) is not None or folded in seen:
            continue
        seen.add(folded)
        example, form = _plain(item.get("example")), _plain(item.get("form"))
        if reverse_example_issue(example, form, word, language, target) is None:
            kept.append(Equivalent(_headword_case(word, form, example), example))
        else:
            kept.append(Equivalent(_headword_case(word, "", ""), ""))
        if len(kept) == MAX_EQUIVALENTS:
            break
    return tuple(kept)


def _plain(value: Any) -> str:
    if not isinstance(value, str):
        return ""
    return " ".join(unicodedata.normalize("NFC", value).split())


def json_object(raw: str) -> dict | None:
    """The JSON object the text opens with, read past a string value's missing or curly quotes."""
    start = raw.find("{")
    if start < 0:
        return None
    text = raw[start:]
    candidates = (
        text,
        _UNQUOTED_VALUE.sub(r'\1"', text),
        _TYPOGRAPHIC_VALUE.sub(r'\1"\2"', text),
    )
    for candidate in candidates:
        try:
            value, _consumed = json.JSONDecoder().raw_decode(candidate)
        except ValueError:
            continue
        return value if isinstance(value, dict) else None
    return None


def parse_submission_language(
    raw: str, language: Language, target: str = DEFAULT_TARGET_LANGUAGE
) -> str:
    """The language the answer says typed input is in: "source", "target" or another's code.

    An answer that names none, or names it unreadably, leaves the input in its tab's
    language, which is where it was before the answer named any.
    """
    delimiter_at = raw.find(CARD_DELIMITER)
    payload = _card_block(raw[delimiter_at + len(CARD_DELIMITER) :]) if delimiter_at >= 0 else None
    value = payload.get("submission_language") if payload is not None else None
    named = value.strip().casefold() if isinstance(value, str) else ""
    target_entry = catalog_language_named(target)
    if named == language.code:
        return "source"
    if target_entry is not None and named == target_entry.code:
        return "target"
    if named in {"source", "target"} or _LANGUAGE_CODE.fullmatch(named):
        return named
    return "source"


def _card_block(block: str) -> dict | None:
    """The block, also where only the card's own repairs can read it."""
    if (payload := json_object(block)) is not None:
        return payload
    try:
        value = decoded_payload(block)
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


def extract_answer(  # noqa: PLR0913 - the whole request the answer is read against.
    raw: str,
    submitted: str,
    language: Language,
    *,
    unit_intent: bool = False,
    context: str = "",
    target: str = DEFAULT_TARGET_LANGUAGE,
) -> ParsedAnswer | None:
    """Extract and validate the hidden answer, returning None when unusable."""
    if len(raw) > MAX_COMPLETE_ANSWER_CHARS:
        logger.warning(
            "oversized answer for %s/%r: %s characters exceeds the %s-character bound",
            language.code,
            submitted,
            len(raw),
            MAX_COMPLETE_ANSWER_CHARS,
        )
        return None
    delimiter_at = raw.find(CARD_DELIMITER)
    if delimiter_at < 0:
        logger.warning(
            "no answer block for %s/%r: the answer never wrote the delimiter",
            language.code,
            submitted,
        )
        return None
    payload = raw[delimiter_at + len(CARD_DELIMITER) :]
    try:
        return parse_answer_payload(
            payload,
            submitted,
            language,
            unit_intent=unit_intent,
            context=context,
            target=target,
        )
    except CardParseError as exc:
        # The context is logged beside the payload because most rejections are about
        # the two of them disagreeing: without the sentence that was asked about, a
        # copy that missed it by one word reads exactly like an invented one.
        logger.warning(
            "unusable answer block for %s/%r in context %r: %s; payload %s",
            language.code,
            submitted,
            context,
            exc,
            _logged(payload),
        )
        return None


def _logged(payload: str) -> str:
    payload = payload.strip()
    if len(payload) <= PAYLOAD_LOG_LIMIT:
        return repr(payload)
    return f"{payload[:PAYLOAD_LOG_LIMIT]!r} … ({len(payload)} chars)"
