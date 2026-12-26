"""Matching a form inside an example sentence: the sentence marked and gapped at it."""

import re
import unicodedata
from collections import Counter
from html import escape, unescape

from echo_words.languages import DEFAULT_TARGET_LANGUAGE, Language
from echo_words.scripts import sentence_is_source_language
from echo_words.wording import SOURCE_TOKEN

BOLD_SPAN = re.compile(r"<b>([^<>]+)</b>")
_ADJACENT_BOLD_SPANS = re.compile(r"</b>(\s+)<b>")


def normalized_sentence_forms(
    highlighted: str,
    language: Language | None = None,
    target: str = DEFAULT_TARGET_LANGUAGE,
) -> tuple[str, str] | None:
    # Neighbouring spans are tried merged first: one contiguous unit earns one blank.
    for candidate in (_ADJACENT_BOLD_SPANS.sub(r"\1", highlighted), highlighted):
        if _marked_sentence_usable(candidate, language, target):
            return candidate, BOLD_SPAN.sub("___", candidate)
    return None


def _marked_sentence_usable(
    highlighted: str,
    language: Language | None = None,
    target: str = DEFAULT_TARGET_LANGUAGE,
) -> bool:
    spans = list(BOLD_SPAN.finditer(highlighted))
    if not spans or "___" in highlighted:
        return False
    outside = unescape(BOLD_SPAN.sub("", highlighted))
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


def generated_target_covers_submitted_tokens(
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
        for span in BOLD_SPAN.findall(highlighted)
        for token in SOURCE_TOKEN.finditer(unescape(span))
    )
    return all(
        in_target[token] >= min(count, in_text[token])
        for token, count in submitted.items()
        if in_text[token]
    )


def _fold(value: str) -> str:
    return unicodedata.normalize("NFC", value).casefold()
