"""Checking and normalizing a wording, whether the reader typed it or an answer gave it."""

import re
import unicodedata

from echo_words.i18n import DEFAULT_LOCALE, message
from echo_words.languages import ALLOWED_SCRIPTS, Language
from echo_words.scripts import fold_for_match, letter_script

MAX_WORD_LENGTH = 50
MAX_CONTEXT_LENGTH = 500
# Tapping a suggested unit resubmits it with its text as the context, so a text
# longer than the context bound would be truncated on the way back in.
MAX_TEXT_LENGTH = MAX_CONTEXT_LENGTH

# Word-internal punctuation the languages in scope actually use.
_EXTRA_WORD_CHARS = frozenset(" -'’")
# The one mark a unit's words may carry between them, as a formula's own wording does
# (`No, thanks`); a semicolon, slash or glued mark is notation or a slip, not a wording.
_COMMA_BETWEEN_WORDS = re.compile(r"(?<=[^\W\d_]), (?=[^\W\d_])")

_WORD_EDGES = re.compile(r"^[^\w]+|[^\w]+$", re.UNICODE)
SOURCE_TOKEN = re.compile(r"[^\W\d_]+(?:[-'’][^\W\d_]+)*", re.UNICODE)


def normalize_submission(text: str, lookup_only: bool = False) -> tuple[str, bool, bool]:
    """Strip the leading ``?`` and ``!`` shortcuts, in either order.

    Returns the text, whether it is a lookup only, and whether it was forced to be read
    as the target language.
    """
    normalized = unicodedata.normalize("NFC", text).strip()
    forced = False
    while normalized[:1] in {"?", "!"}:
        lookup_only = lookup_only or normalized[0] == "?"
        forced = forced or normalized[0] == "!"
        normalized = normalized[1:].strip()
    return normalized, lookup_only, forced


def split_words(text: str) -> list[str]:
    """Split into words, dropping the punctuation that hangs off their edges."""
    return [word for word in (_WORD_EDGES.sub("", part) for part in text.split()) if word]


def plain_unit(text: str) -> str:
    """Drop the punctuation hanging off a unit's edges: a shared selection carries it."""
    return _WORD_EDGES.sub("", text)


def unit_wording(text: str) -> str:
    """A unit by its words alone, composed first, as the API does, so a combining accent
    is never stripped as an edge mark."""
    return plain_unit(unicodedata.normalize("NFC", text))


def without_word_commas(text: str) -> str:
    """The wording with each comma between two of its words read as the space after it."""
    return _COMMA_BETWEEN_WORDS.sub(" ", text)


def same_wording(first: str, second: str, language: Language) -> bool:
    """Whether two spellings are one wording: letter case, script, the punctuation at
    their edges and a comma between their words are no part of how a wording is spelled."""
    return fold_for_match(without_word_commas(unit_wording(first)), language) == fold_for_match(
        without_word_commas(unit_wording(second)),
        language,
    )


def plain_text(text: str) -> str:
    """Reduce pasted text to single-spaced printable characters, under no length bound."""
    printable = "".join(char if char.isprintable() else " " for char in text)
    return " ".join(unicodedata.normalize("NFC", printable).split())


def sanitize_context(text: str) -> str:
    """Reduce a pasted phrase to plain single-spaced text of bounded length."""
    return plain_text(text)[:MAX_CONTEXT_LENGTH]


def unit_context(context: str, unit: str, language: Language) -> str:
    """The context, or nothing where it holds no word beyond the unit's own: a card's
    sentence must keep a word outside the unit, so such a context could never card."""
    own = {fold_for_match(match.group(), language) for match in SOURCE_TOKEN.finditer(unit)}
    words = {fold_for_match(match.group(), language) for match in SOURCE_TOKEN.finditer(context)}
    return context if words - own else ""


def validate_word(
    word: str,
    language: Language,
    locale: str = DEFAULT_LOCALE,
    *,
    comma_between_words: bool = False,
) -> str | None:
    """Return a short hint for the user when the word is unusable, or ``None`` when it is fine."""
    if not word:
        return message("word.empty", locale)
    if len(word) > MAX_WORD_LENGTH:
        return message("word.too_long", locale, limit=MAX_WORD_LENGTH)
    letters = without_word_commas(word) if comma_between_words else word
    return _validate_script(letters, language, locale)


def validate_text(text: str, language: Language, locale: str = DEFAULT_LOCALE) -> str | None:
    """Return a short hint when running text is unusable, or ``None`` when it is fine."""
    if not text:
        return message("word.empty", locale)
    if len(text) > MAX_TEXT_LENGTH:
        return message("text.too_long", locale, limit=MAX_TEXT_LENGTH)
    words = split_words(text)
    if not words:
        return message("word.empty", locale)
    for word in words:
        hint = _validate_script(word, language, locale, letters_only=True)
        if hint is not None:
            return hint
    return None


def _validate_script(
    word: str,
    language: Language,
    locale: str,
    *,
    letters_only: bool = False,
) -> str | None:
    # ``letters_only`` skips digits and punctuation instead of refusing them, so running
    # text keeps its commas, numbers and quotation marks while each word keeps the rule.
    allowed = ALLOWED_SCRIPTS[language.script]
    seen: set[str] = set()
    for char in word:
        script = letter_script(char)
        if script is None:
            if char.isalpha():
                return _script_hint(language, locale)
            if letters_only or char in _EXTRA_WORD_CHARS:
                continue
            return message("word.non_letter", locale)
        if script not in allowed:
            return _script_hint(language, locale)
        seen.add(script)
    if not seen:
        return None if letters_only else message("word.empty", locale)
    if len(seen) > 1:
        return message("word.mixed_scripts", locale)
    return None


def _script_hint(language: Language, locale: str) -> str:
    return message(
        "word.script",
        locale,
        language=language.name,
        script=message(f"script.{language.script}", locale),
    )
