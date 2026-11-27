"""Validated compact data extracted from a merged language-model answer."""

import itertools
import json
import re
import unicodedata
from collections import Counter
from contextlib import suppress
from dataclasses import dataclass, replace
from html import escape, unescape
from typing import Any, Literal

from echo_words.languages import (
    DEFAULT_TARGET_LANGUAGE,
    SOURCE_TOKEN,
    Language,
    fold_for_match,
    plain_unit,
    sentence_is_source_language,
    unit_wording,
    validate_word,
    without_word_commas,
)
from echo_words.sanitizer import normalize_emphasis, sanitize_html
from echo_words.segments import Segment, fill_text_segments, parse_component_segments

MAX_EXAMPLES_PER_MEANING = 2
# The source language whose unit answers say, per meaning, whether the unit is a noun and
# which article it takes, so that its card can carry `der Hund` rather than `Hund`.
GERMAN = "de"
GERMAN_ARTICLES = ("der", "die", "das")
_ARTICLE_SEPARATOR = re.compile(r"\s*(?:/|,|\boder\b)\s*")
_ADJECTIVE_ENDINGS = ("en", "em", "er", "es", "e")
type AnswerKind = Literal["unit", "text"]
type WordRelation = Literal["same", "morphology", "typo"]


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


@dataclass(frozen=True)
class Example:
    text: str
    translation: str
    highlighted: str
    gapped: str
    marked_by_answer: bool = False


@dataclass(frozen=True)
class Nominal:
    """A German noun's nominative definite article or articles, and the headword as it
    reads after them."""

    articles: tuple[str, ...]
    form: str

    @property
    def display(self) -> str:
        return f"{'/'.join(self.articles)} {self.form}"


@dataclass(frozen=True)
class Meaning:
    label: str
    translations: list[str]
    examples: list[Example]
    nominal: Nominal | None = None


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
        """The headword as the card prints it: a German noun's with its article.

        Only the card shows that form; the lemma stays what spelling, attestation, chips
        and audio are about.
        """
        nominal = self.meaning.nominal
        return self.word if nominal is None else nominal.display


@dataclass(frozen=True)
class ParsedUnit:
    kind: Literal["unit"]
    note: Note
    word_relation: WordRelation
    suggestion: str | None
    segments: list[Segment]


@dataclass(frozen=True)
class ParsedText:
    kind: Literal["text"]
    segments: list[Segment]


type ParsedAnswer = ParsedUnit | ParsedText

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
_BOLD_SPAN = re.compile(r"<b>([^<>]+)</b>")
_ADJACENT_BOLD_SPANS = re.compile(r"</b>(\s+)<b>")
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
        value = _decoded(payload)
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
    retained, remap, ungrammatical = _parsed_meanings(raw_meanings, request)
    if not retained:
        raise CardParseError("answer.meanings contains no usable meaning")
    raw_sense = _context_sense(card.get("context_sense"), len(raw_meanings))
    if context and raw_sense is not None and raw_sense not in remap:
        # Falling back to sense 0 here cards a sense the answer did not choose, and
        # then fails the context check below — which names the sentence, not the sense
        # that went missing. Two different faults must not share one message.
        raise CardParseError("the sense the answer chose for the context was dropped")
    sense = remap.get(raw_sense, 0)
    for raw_index, reason in ungrammatical.items():
        # A bare German noun would be carded without the gender a learner must memorise
        # with it, and guessing that from the word's ending would teach a wrong one.
        if remap[raw_index] == sense:
            raise CardParseError(f"the carded meaning: {reason}")
    lemma, typed = _without_own_article(headword, submitted, retained[sense].nominal)
    word_relation, lemma, suggestion = _word_relation(
        _relation_claim(card.get("word_relation"), lemma, typed, language),
        _suggestion_claim(card.get("suggestion"), lemma, typed, retained[sense].nominal, language),
        lemma,
        typed,
        language,
    )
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
    )


def _parsed_meanings(
    raw_meanings: list[Any],
    request: "_Request",
) -> tuple[list[Meaning], dict[int, int], dict[int, str]]:
    """The retained meanings, where each raw index landed, and why a German meaning's
    noun claim is unsound, kept until it is known whether that meaning is the carded one."""
    # A missing label never drops a sense. Labels tell retained senses apart on a bare
    # front, and an unlabelled front is merely less informative; dropping the sense
    # instead cards whichever sibling happened to carry a label, and the answer orders
    # the commonest sense first, so that is the one a label rule would delete.
    retained: list[Meaning] = []
    remap: dict[int, int] = {}
    ungrammatical: dict[int, str] = {}
    for raw_index, item in enumerate(raw_meanings):
        meaning = _parse_meaning(item, request)
        if meaning is None:
            continue
        if request.language.code == GERMAN:
            try:
                meaning = replace(meaning, nominal=_nominal(item, request.target_lexeme))
            except CardParseError as exc:
                ungrammatical[raw_index] = str(exc)
        remap[raw_index] = len(retained)
        retained.append(meaning)
    return retained, remap, ungrammatical


def _decoded(payload: str) -> Any:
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


def same_wording(first: str, second: str, language: Language) -> bool:
    """Whether two spellings are one wording: letter case, script, the punctuation at
    their edges and a comma between their words are no part of how a wording is spelled."""
    return fold_for_match(without_word_commas(unit_wording(first)), language) == fold_for_match(
        without_word_commas(unit_wording(second)),
        language,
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
        for span in _BOLD_SPAN.findall(example.highlighted)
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
    return Meaning(_sense_label(value.get("label"), translations, request), translations, examples)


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
    text = _BOLD_SPAN.sub(lambda match: match.group(1), marked)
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
    sentence_forms = _normalized_sentence_forms(
        sanitize_html(marked),
        request.language,
        request.target,
    )
    if sentence_forms is not None and (
        request.context
        or _generated_target_covers_submitted_tokens(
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


def _normalized_sentence_forms(
    highlighted: str,
    language: Language | None = None,
    target: str = DEFAULT_TARGET_LANGUAGE,
) -> tuple[str, str] | None:
    # Neighbouring spans are tried merged first: one contiguous unit earns one blank.
    for candidate in (_ADJACENT_BOLD_SPANS.sub(r"\1", highlighted), highlighted):
        if _marked_sentence_usable(candidate, language, target):
            return candidate, _BOLD_SPAN.sub("___", candidate)
    return None


def _marked_sentence_usable(
    highlighted: str,
    language: Language | None = None,
    target: str = DEFAULT_TARGET_LANGUAGE,
) -> bool:
    spans = list(_BOLD_SPAN.finditer(highlighted))
    if not spans or "___" in highlighted:
        return False
    outside = unescape(_BOLD_SPAN.sub("", highlighted))
    # The sentence around the unit has to be in the language being learned. A target
    # sentence with the source word wedged into it is a card front teaching nothing.
    if language is not None and not sentence_is_source_language(outside, language, target):
        return False
    return bool(
        "<" not in outside
        and any(char.isalpha() for char in outside)
        and all(any(char.isalpha() for char in unescape(match.group(1))) for match in spans),
    )


def context_sentence_forms(
    context: str,
    selected_surface: str,
    language: Language | None = None,
    target: str = DEFAULT_TARGET_LANGUAGE,
) -> tuple[str, str] | None:
    """The sentence marked and gapped at the surface's whole tokens, in order, or None.

    Whole tokens, so «сто» is never found inside «место».
    """
    wanted = [_fold(match.group()) for match in SOURCE_TOKEN.finditer(selected_surface)]
    if not wanted:
        return None
    matches = list(SOURCE_TOKEN.finditer(context))
    selected = []
    cursor = 0
    for token in wanted:
        found = next(
            (
                match
                for match in matches
                if match.start() >= cursor and _fold(match.group()) == token
            ),
            None,
        )
        if found is None:
            return None
        selected.append(found)
        cursor = found.end()
    highlighted: list[str] = []
    gapped: list[str] = []
    cursor = 0
    for match in selected:
        before = escape(context[cursor : match.start()])
        form = escape(context[match.start() : match.end()])
        highlighted.extend((before, "<b>", form, "</b>"))
        gapped.extend((before, "___"))
        cursor = match.end()
    tail = escape(context[cursor:])
    highlighted.append(tail)
    gapped.append(tail)
    result = "".join(highlighted), "".join(gapped)
    return result if _marked_sentence_usable(result[0], language, target) else None


def _generated_target_covers_submitted_tokens(
    text: str,
    highlighted: str,
    selected_surface: str,
    target_lexeme: str,
) -> bool:
    target_tokens = {_fold(match.group()) for match in SOURCE_TOKEN.finditer(target_lexeme)}
    submitted = Counter(
        token
        for match in SOURCE_TOKEN.finditer(selected_surface)
        if (token := _fold(match.group())) in target_tokens
    )
    in_text = Counter(_fold(match.group()) for match in SOURCE_TOKEN.finditer(text))
    in_target = Counter(
        _fold(token.group())
        for span in _BOLD_SPAN.findall(highlighted)
        for token in SOURCE_TOKEN.finditer(unescape(span))
    )
    return all(
        in_target[token] >= min(count, in_text[token])
        for token, count in submitted.items()
        if in_text[token]
    )


def _nominal(value: dict[str, Any], headword: str) -> Nominal | None:
    """The noun's article and the headword as it reads after it, or None for a unit that
    is no noun; a meaning that does not say which, or contradicts itself, raises."""
    noun = value.get("noun")
    if not isinstance(noun, bool):
        raise CardParseError("a German meaning does not say whether it is a noun")
    articles = _articles(value.get("articles"))
    if not noun:
        if articles:
            raise CardParseError("a German meaning that is no noun names an article")
        return None
    if not articles:
        raise CardParseError("a German noun names no article")
    base = _after_article(headword, articles)
    form = _after_article(_plain(value.get("noun_form")) or headword, articles)
    if base is None or form is None or not _same_lexical_unit(form, base):
        raise CardParseError("a German noun's form after its article is not its headword")
    return Nominal(articles, form)


def _articles(value: Any) -> tuple[str, ...]:
    items = _ARTICLE_SEPARATOR.split(value) if isinstance(value, str) else value
    if items is None:
        return ()
    if not isinstance(items, list) or not all(isinstance(item, str) for item in items):
        raise CardParseError("a German meaning's articles are not a list of articles")
    articles: list[str] = []
    for item in items:
        article = item.strip().casefold()
        if not article:
            continue
        if article not in GERMAN_ARTICLES:
            raise CardParseError(f"{item!r} is not a German definite article")
        if article not in articles:
            articles.append(article)
    return tuple(articles)


def _after_article(wording: str, articles: tuple[str, ...]) -> str | None:
    """The wording without an article it already opens with, so the card never doubles
    one; None where it opens with another article or is nothing but one."""
    words = unicodedata.normalize("NFC", wording).split()
    if words and words[0].casefold() in GERMAN_ARTICLES:
        if words[0].casefold() not in articles:
            return None
        words = words[1:]
    return " ".join(words) or None


def _same_lexical_unit(form: str, headword: str) -> bool:
    """Whether the form is the headword with nothing changed but an adjective's ending:
    `heißer Draht` reads `heiße Draht` after `der`, `Bekannter` reads `Bekannte`."""
    shown, headed = form.casefold().split(), headword.casefold().split()
    if len(shown) != len(headed):
        return False
    last = len(headed) - 1
    for index, (word, lemma) in enumerate(zip(shown, headed, strict=True)):
        if word == lemma:
            continue
        if index < last and _adjective_stem(word) == _adjective_stem(lemma):
            continue
        # A noun's own ending never changes after its article; only a noun made of an
        # adjective loses the strong ending it is headed with.
        if index == last and lemma.endswith(("er", "es")) and word == lemma[:-1]:
            continue
        return False
    return True


def _adjective_stem(word: str) -> str:
    for ending in _ADJECTIVE_ENDINGS:
        if word.endswith(ending) and len(word) > len(ending) + 1:
            return word[: -len(ending)]
    return word


def _relation_claim(value: Any, headword: str, submitted: str, language: Language) -> Any:
    """The declared relation, except that a German noun typed with its article is no
    misspelling of the headword without it."""
    if value != "typo" or language.code != GERMAN:
        return value
    if not (_opens_with_article(submitted) or _opens_with_article(headword)):
        return value
    typed = _after_article(submitted, GERMAN_ARTICLES) or ""
    headed = _after_article(headword, GERMAN_ARTICLES) or ""
    return None if same_wording(typed, headed, language) else value


def _without_own_article(
    headword: str,
    submitted: str,
    nominal: Nominal | None,
) -> tuple[str, str]:
    """The headword and the typed wording without the carded noun's own article, so the
    lemma stays bare and an article alone never reads as another form of the word."""
    if nominal is None:
        return headword, submitted
    return (
        _after_article(headword, nominal.articles) or headword,
        _after_article(submitted, nominal.articles) or submitted,
    )


def _suggestion_claim(
    value: Any,
    headword: str,
    submitted: str,
    nominal: Nominal | None,
    language: Language,
) -> Any:
    """The suggestion, or None where it is only the headword or the typed wording with the
    carded noun's own article, which offers nothing beyond the card itself."""
    if nominal is None or not isinstance(value, str):
        return value
    bare = _after_article(_submitted_spelling(value), nominal.articles)
    if bare is None:
        return value
    if same_wording(bare, headword, language) or same_wording(
        bare, _submitted_spelling(submitted), language
    ):
        return None
    return value


def _opens_with_article(wording: str) -> bool:
    words = wording.split()
    return len(words) > 1 and words[0].casefold() in GERMAN_ARTICLES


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


def _fold(value: str) -> str:
    return unicodedata.normalize("NFC", value).casefold()


def _plain(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def _object(value: Any, path: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise CardParseError(f"{path} must be an object")
    return value
