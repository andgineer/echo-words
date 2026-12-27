"""Reading the answer's hidden payload into the data a card is made of."""

import itertools
import json
import re
import unicodedata
from contextlib import suppress
from dataclasses import dataclass, replace
from html import unescape
from typing import Any

from echo_words.card import (
    Example,
    Meaning,
    Note,
    ParsedAnswer,
    ParsedText,
    ParsedUnit,
    WordRelation,
)
from echo_words.example_forms import (
    BOLD_SPAN,
    context_sentence_forms,
    generated_target_covers_submitted_tokens,
    normalized_sentence_forms,
)
from echo_words.languages import DEFAULT_TARGET_LANGUAGE, Language
from echo_words.sanitizer import normalize_emphasis, sanitize_html
from echo_words.scripts import fold_for_match, sentence_is_source_language
from echo_words.segments import fill_text_segments, parse_component_segments
from echo_words.wording import (
    SOURCE_TOKEN,
    plain_unit,
    same_wording,
    split_words,
    unit_wording,
    validate_word,
    without_word_commas,
)

MAX_EXAMPLES_PER_MEANING = 2


class CardParseError(ValueError):
    """The hidden answer payload is not usable."""


@dataclass(frozen=True)
class _Request:
    """What an answer is being read for: the two languages and the wording asked about."""

    language: Language
    target: str
    context: str
    selected_surface: str
    target_lexeme: str


_UNIT_FIELDS = frozenset(
    {
        "word",
        "word_relation",
        "suggestion",
        "meanings",
        "context_sense",
        "context_translation",
        "context_surface",
        "segments",
    },
)
_TEXT_FIELDS = frozenset({"combinations"})
_BOLD_TAG = re.compile(r"</?b>")
# The colon must close a key, or the repair would also fire inside a string value.
_BARE_VALUE = re.compile(r'(?<=")(:\s*)(?![\s"\[{\d-]|true|false|null)([^,}\]\n"]*[^\s,}\]\n"])')
_FULL_STOP_SEPARATOR = re.compile(r'([}\]])\s*\.\s*(")')
_NON_ESCAPE = re.compile(r'\\(?=[^\\"/bfnrtu])')


def parse_answer_payload(  # noqa: C901, PLR0912, PLR0913 - the answer discriminator.
    payload: str,
    submitted: str,
    language: Language,
    *,
    unit_intent: bool = False,
    context: str = "",
    target: str = DEFAULT_TARGET_LANGUAGE,
) -> ParsedAnswer:
    """Parse the first JSON object and enforce the answer branch and request intent."""
    try:
        value = decoded_payload(payload)
    except (json.JSONDecodeError, TypeError) as exc:
        raise CardParseError(f"answer payload is not valid JSON: {exc}") from exc
    card = _object(value, "answer")
    kind = card.get("kind")
    if kind == "text":
        if unit_intent:
            raise CardParseError("a unit-intent request returned text")
        if any(key in card for key in _UNIT_FIELDS):
            raise CardParseError("a text answer contains unit fields")
        try:
            segments = fill_text_segments(card.get("combinations"), submitted, language)
        except Exception as exc:
            raise CardParseError(str(exc)) from exc
        return ParsedText("text", segments)
    if kind != "unit":
        raise CardParseError("answer.kind must be unit or text")
    if any(key in card for key in _TEXT_FIELDS):
        raise CardParseError("a unit answer contains text combinations")

    headword = _headword(card.get("word"), language)
    raw_meanings = card.get("meanings")
    if not isinstance(raw_meanings, list) or not raw_meanings:
        raise CardParseError("answer.meanings must be a non-empty list")
    request = _Request(language, target, context, submitted, headword)
    retained, remap = _parsed_meanings(raw_meanings, request)
    if not retained:
        raise CardParseError("answer.meanings contains no usable meaning")
    raw_sense = _context_sense(card.get("context_sense"), len(raw_meanings))
    if context and raw_sense is not None and raw_sense not in remap:
        # Falling back to sense 0 here cards a sense the answer did not choose, and
        # then fails the context check below — which names the sentence, not the sense
        # that went missing. Two different faults must not share one message.
        raise CardParseError("the sense the answer chose for the context was dropped")
    sense = remap.get(raw_sense, 0)
    written_suggestion = card.get("suggestion")
    frame = _citation_frame(headword, retained[sense].citation, language)
    typed = _set_aside(submitted, headword, frame)
    suggested = (
        _set_aside(written_suggestion, headword, frame)
        if isinstance(written_suggestion, str)
        else written_suggestion
    )
    word_relation, lemma, advice = _word_relation(
        card.get("word_relation"),
        suggested,
        headword,
        typed,
        language,
    )
    suggestion = _as_written(advice, suggested, written_suggestion)
    if context:
        retained[sense] = _with_context_example(
            retained[sense],
            card.get("context_translation"),
            card.get("context_surface"),
            request,
        )
    if not _marked_in_an_example(lemma, retained, language):
        raise CardParseError("answer.word has a comma between words no example marks")
    note = Note(lemma, retained, sense)
    try:
        segments = parse_component_segments(
            card.get("segments"),
            language,
            context=note.meaning.examples[0].text,
        )
    except Exception as exc:
        raise CardParseError(str(exc)) from exc
    return ParsedUnit(
        "unit",
        note,
        word_relation,
        suggestion,
        segments,
        typed,
    )


def _parsed_meanings(
    raw_meanings: list[Any],
    request: "_Request",
) -> tuple[list[Meaning], dict[int, int]]:
    """The retained meanings and where each raw index landed."""
    # A missing label never drops a sense. Labels tell retained senses apart on a bare
    # front, and an unlabelled front is merely less informative; dropping the sense
    # instead cards whichever sibling happened to carry a label, and the answer orders
    # the commonest sense first, so that is the one a label rule would delete.
    retained: list[Meaning] = []
    remap: dict[int, int] = {}
    for raw_index, item in enumerate(raw_meanings):
        meaning = _parse_meaning(item, request)
        if meaning is None:
            continue
        remap[raw_index] = len(retained)
        retained.append(meaning)
    return retained, remap


def decoded_payload(payload: str) -> Any:
    """Decode the payload, repairing only punctuation slips a model makes under load.

    A repair is a guess about intent, so it stands only when it yields valid JSON;
    the value it produces still faces every check below.
    """
    text = payload.lstrip()
    try:
        return json.JSONDecoder().raw_decode(text)[0]
    except (json.JSONDecodeError, TypeError) as first:
        error = first
    repairs = (_quote_bare_values, _comma_for_full_stop, _drop_stray_escape)
    # Fewest repairs first, and each combination starts from the original text: a
    # repair which does not apply must not corrupt the input of the one which does.
    for size in range(1, len(repairs) + 1):
        for combination in itertools.combinations(repairs, size):
            repaired = text
            for repair in combination:
                repaired = repair(repaired)
            with suppress(json.JSONDecodeError, TypeError):
                return json.JSONDecoder().raw_decode(repaired)[0]
    raise error


def _quote_bare_values(text: str) -> str:
    """Put quotes back around a bare string value: ``"label": ити се``."""
    return _BARE_VALUE.sub(lambda match: f'{match.group(1)}"{match.group(2)}"', text)


def _comma_for_full_stop(text: str) -> str:
    """Restore a comma typed as a full stop between two items: ``}]}]. "segments"``."""
    return _FULL_STOP_SEPARATOR.sub(r"\1, \2", text)


def _drop_stray_escape(text: str) -> str:
    """Drop a backslash which escapes nothing: ``"\\прекратить"``."""
    return _NON_ESCAPE.sub("", text)


def parse_card_payload(
    payload: str,
    word: str,
    language: Language,
    *,
    context: str = "",
    target: str = DEFAULT_TARGET_LANGUAGE,
) -> ParsedUnit:
    """Parse a payload which the caller already knows must be a unit."""
    parsed = parse_answer_payload(
        payload,
        word,
        language,
        unit_intent=True,
        context=context,
        target=target,
    )
    if not isinstance(parsed, ParsedUnit):
        raise CardParseError("answer is not a unit")
    return parsed


def _headword(value: Any, language: Language) -> str:
    if not isinstance(value, str):
        raise CardParseError("answer.word must be a non-empty string")
    headword = unicodedata.normalize("NFC", value).strip()
    if not headword or not _usable_wording(headword, language, comma_between_words=True):
        raise CardParseError("answer.word is not a usable dictionary headword")
    return headword


def _usable_wording(wording: str, language: Language, *, comma_between_words: bool = False) -> bool:
    # A headword keeps punctuation that belongs to its chunk (`Happy birthday!`), so
    # it is judged by its words, as a submitted unit is.
    return (
        validate_word(plain_unit(wording), language, comma_between_words=comma_between_words)
        is None
    )


def _marked_in_an_example(headword: str, meanings: list[Meaning], language: Language) -> bool:
    """Whether one span the answer itself marked holds a headword a comma runs through, comma
    and all: a formula's does (`<b>Danke, gleichfalls</b>!`), notation's (`Hund, der`) never."""
    wording = " ".join(unit_wording(headword).split())
    if without_word_commas(wording) == wording:
        return True
    held = re.compile(rf"(?<!\w){re.escape(fold_for_match(wording, language))}(?!\w)")
    return any(
        held.search(fold_for_match(" ".join(unescape(span).split()), language))
        for meaning in meanings
        for example in meaning.examples
        if example.marked_by_answer
        for span in BOLD_SPAN.findall(example.highlighted)
    )


def _parse_meaning(value: Any, request: "_Request") -> Meaning | None:
    if not isinstance(value, dict):
        return None
    translations_value = value.get("translations", value.get("translation"))
    if isinstance(translations_value, str):
        translations_value = [translations_value]
    if not isinstance(translations_value, list):
        return None
    translations = [
        item.strip() for item in translations_value if isinstance(item, str) and item.strip()
    ]
    if not translations:
        return None
    examples = _usable_examples(value.get("examples"), request)
    if not examples:
        return None
    return Meaning(
        _sense_label(value.get("label"), translations, request),
        translations,
        examples,
        _citation(value.get("citation"), request),
    )


def _sense_label(value: Any, translations: list[str], request: "_Request") -> str:
    if not isinstance(value, str):
        return ""
    return usable_sense_label(value, translations, request.language, request.target)


def usable_sense_label(
    label: str,
    translations: list[str],
    language: Language,
    target: str = DEFAULT_TARGET_LANGUAGE,
) -> str:
    """The cue as it may be printed beside the headword on the bare front, or nothing.

    That front's answer is the target-language translation, so a cue written in the
    target language, or one repeating a word of this sense's own translations, hands
    over the answer the card asks for. Dropping it only makes the front less
    informative, which is why an unusable cue empties rather than sinking the sense.
    """
    cue = label.strip()
    if not cue or not sentence_is_source_language(cue, language, target):
        return ""
    answered = {
        fold_for_match(match.group(), language)
        for translation in translations
        for match in SOURCE_TOKEN.finditer(translation)
    }
    cued = {fold_for_match(match.group(), language) for match in SOURCE_TOKEN.finditer(cue)}
    return "" if cued & answered else cue


def _usable_examples(value: Any, request: "_Request") -> list[Example]:
    values = [value] if isinstance(value, dict) else value
    if not isinstance(values, list):
        return []
    examples: list[Example] = []
    for item in values:
        if example := _parse_example(item, request):
            examples.append(example)
        if len(examples) == MAX_EXAMPLES_PER_MEANING:
            break
    return examples


def _parse_example(value: Any, request: "_Request") -> Example | None:
    if not isinstance(value, dict):
        return None
    translation = _plain(value.get("translation"))
    highlighted_raw = value.get("highlighted")
    marked = normalize_emphasis(_plain(highlighted_raw)) if isinstance(highlighted_raw, str) else ""
    # The sentence is the highlight without its marks, so no other markup may appear
    # there: sanitizing it away would leave the escaped residue inside the sentence.
    if not translation or not marked or any(char in _BOLD_TAG.sub("", marked) for char in "<>"):
        return None
    text = BOLD_SPAN.sub(lambda match: match.group(1), marked)
    if not text:
        return None
    forms = _example_forms(text, marked, request)
    if forms is None:
        return None
    return Example(text, translation, *forms)


def _example_forms(text: str, marked: str, request: "_Request") -> tuple[str, str, bool] | None:
    """The marking the card carries, and whether it is the model's: the model's where it
    is sound, ours where it is not.

    A whole-sentence bold and a two-token surface with one token marked are the same
    fault — the sentence is right and the marking of it is wrong — and both used to cost
    the example, its sense, and usually the card. The sentence and the wording asked
    about are both ours, so the marking is simply redone from them; only a sentence our
    tokens cannot be found in is beyond it.
    """
    sentence_forms = normalized_sentence_forms(
        sanitize_html(marked),
        request.language,
        request.target,
    )
    if sentence_forms is not None and (
        request.context
        or generated_target_covers_submitted_tokens(
            text,
            sentence_forms[0],
            request.selected_surface,
            request.target_lexeme,
        )
    ):
        return *sentence_forms, True
    forms = context_sentence_forms(
        text,
        request.selected_surface,
        request.language,
        request.target,
    )
    return None if forms is None else (*forms, False)


def _with_context_example(
    meaning: Meaning,
    translation: Any,
    surface: Any,
    request: "_Request",
) -> Meaning:
    """The sense the answer chose, with the reader's own sentence as its first example.

    The sentence is the backend's and so is its marking. What only the answer can give
    is asked for instead: which sense the unit carries here, what the sentence means,
    and which of its words the unit actually is — a separable verb submitted as
    `aufstehen` stands in the sentence as `steht … auf`, and no rule the backend can
    write will find that. So nothing is copied and nothing is compared.
    """
    forms = context_sentence_forms(
        request.context,
        _plain(surface) or request.selected_surface,
        request.language,
        request.target,
    ) or context_sentence_forms(
        request.context,
        request.selected_surface,
        request.language,
        request.target,
    )
    if forms is None:
        # The submitted unit is not in the sentence it was said to come from, so the
        # request itself does not hold together and no card can be built for it.
        raise CardParseError("the submitted unit does not occur in the supplied context")
    # Asked for, and not a condition of the card: no card field carries an example's
    # translation, so refusing the answer over a missing one would be a rejection in
    # the shape of the rejection this whole change removed.
    example = Example(request.context, _plain(translation), *forms)
    kept = [item for item in meaning.examples if item.text != request.context]
    return replace(meaning, examples=[example, *kept][:MAX_EXAMPLES_PER_MEANING])


def _citation(value: Any, request: "_Request") -> str | None:
    """The sense's citation where it is about the headword and adds something to it, or
    None, and the card prints the headword: a citation never costs the answer its card."""
    if not isinstance(value, str):
        return None
    citation = " ".join(unicodedata.normalize("NFC", value).split())
    # A slash is how a dictionary cites a sense used with either gender, `der/das Joghurt`.
    if not citation or not _usable_wording(citation.replace("/", " "), request.language):
        return None
    if _citation_frame(request.target_lexeme, citation, request.language) is None:
        return None
    return None if citation == request.target_lexeme else citation


@dataclass(frozen=True)
class _Frame:
    """What a citation adds around its headword: whole words before or after it, as an
    article or a gender marker, or letters joined to its first word, as French `l'`."""

    before: int = 0
    after: int = 0
    joined: str = ""


def _citation_frame(headword: str, citation: str | None, language: Language) -> _Frame | None:
    """What the citation adds around the headword, or None where it names something else.

    Only the headword's outer word is matched, since a phrase's adjective may agree with
    the article in front of it (`Kalter Krieg`, `der Kalte Krieg`)."""
    if citation is None:
        return _Frame()
    head = [fold_for_match(word, language) for word in split_words(headword)]
    cited = [fold_for_match(word, language) for word in split_words(citation)]
    extra = len(cited) - len(head)
    if not head or extra < 0:
        return None
    if extra == 0:
        return _joined_frame(head, cited)
    if cited[-1] == head[-1]:
        return _Frame(before=extra)
    return _Frame(after=extra) if cited[0] == head[0] else None


def _joined_frame(head: list[str], cited: list[str]) -> _Frame | None:
    if cited[-1] == head[-1]:
        return _Frame()
    if cited[1:] == head[1:] and cited[0].endswith(head[0]):
        return _Frame(joined=cited[0][: len(cited[0]) - len(head[0])])
    return None


def _set_aside(wording: str, headword: str, frame: _Frame | None) -> str:
    """The wording without what the citation adds around the headword, so `die Hund`,
    `der Hund` and `la maison` are judged as the bare noun is; anything else is untouched."""
    if frame is None:
        return wording
    words = wording.split()
    if frame.joined and len(words) == len(split_words(headword)):
        first = words[0]
        if first.casefold().startswith(frame.joined) and len(first) > len(frame.joined):
            return " ".join([first[len(frame.joined) :], *words[1:]])
        return wording
    added = frame.before + frame.after
    if not added or len(words) != len(split_words(headword)) + added:
        return wording
    return " ".join(words[frame.before : len(words) - frame.after])


def _as_written(advice: str | None, suggested: Any, written: Any) -> str | None:
    """The surviving suggestion as the answer wrote it, so the reader is offered
    `die Straße` and a different noun keeps its own article."""
    if advice is None or not isinstance(written, str) or not isinstance(suggested, str):
        return advice
    return _submitted_spelling(written) if advice == _submitted_spelling(suggested) else advice


def _context_sense(value: Any, meanings: int) -> int | None:
    if not isinstance(value, int) or isinstance(value, bool) or not 0 <= value < meanings:
        return None
    return value


def _word_relation(
    relation_value: Any,
    suggestion_value: Any,
    headword: str,
    submitted: str,
    language: Language,
) -> tuple[WordRelation, str, str | None]:
    """Reconcile the declared relation with the spellings; return the relation and headword."""
    declared = relation_value if relation_value in {"same", "morphology", "typo"} else None
    submitted_spelling = _submitted_spelling(submitted)
    differs = not same_wording(headword, submitted_spelling, language)
    suggestion = _usable_suggestion(suggestion_value, submitted_spelling, language)
    # A typo claim that put the correction in word instead of suggestion still declares
    # one; the headword stays the wording analysed, since the meanings describe it.
    if suggestion is None and differs and declared == "typo":
        suggestion = headword
    # A suggestion repeating the headword would offer the word already being carded.
    advice = (
        None if suggestion is None or plain_unit(suggestion) == plain_unit(headword) else suggestion
    )
    # Only an admitted correction reads as a misspelling. A suggestion beside a same or
    # morphology claim names a more usual spelling for a word the answer did vouch for.
    if declared == "typo" and suggestion is not None:
        return "typo", headword, advice
    return ("same" if not differs else "morphology"), headword, advice


def _usable_suggestion(value: Any, submitted_spelling: str, language: Language) -> str | None:
    if not isinstance(value, str):
        return None
    suggestion = unicodedata.normalize("NFC", value).strip()
    if not suggestion or same_wording(suggestion, submitted_spelling, language):
        return None
    return suggestion if _usable_wording(suggestion, language) else None


def _submitted_spelling(value: str) -> str:
    return unicodedata.normalize("NFC", value).strip()


def _plain(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def _object(value: Any, path: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise CardParseError(f"{path} must be an object")
    return value
