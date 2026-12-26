"""The alphabets languages are written in, and what they prove about a wording."""

import logging
import string
import unicodedata
from functools import lru_cache
from typing import Literal

from echo_words.language_catalog import (
    CatalogLanguage,
    catalog_language,
    catalog_language_named,
)
from echo_words.languages import (
    ALLOWED_SCRIPTS,
    CYRILLIC,
    DEFAULT_TARGET_LANGUAGE,
    LATIN,
    Language,
)

logger = logging.getLogger(__name__)

type ScriptRoute = Literal["target", "source", "shared"]


# Serbian is written in both scripts, so a model answer may come back transliterated
# while the submitted text stays in the other script. Matching folds one onto the other.
_SERBIAN_LATIN = {
    "а": "a",
    "б": "b",
    "в": "v",
    "г": "g",
    "д": "d",
    "ђ": "đ",
    "е": "e",
    "ж": "ž",
    "з": "z",
    "и": "i",
    "ј": "j",
    "к": "k",
    "л": "l",
    "љ": "lj",
    "м": "m",
    "н": "n",
    "њ": "nj",
    "о": "o",
    "п": "p",
    "р": "r",
    "с": "s",
    "т": "t",
    "ћ": "ć",
    "у": "u",
    "ф": "f",
    "х": "h",
    "ц": "c",
    "ч": "č",
    "џ": "dž",
    "ш": "š",
}

# The letters each language writes that the plain 26 Latin ones do not carry — for a
# language written in Cyrillic, that is its whole alphabet. This is what says whether a
# letter of the target language could have been the source language's own. A language
# absent here is read as using its whole script, so nothing is foreign to it and no
# sentence of its is refused for a letter nobody recorded. Letters are written as
# casefolding leaves them, which is the form a sentence is read in: German's ß folds to
# ss, so it is not a letter this test can ever see.
_BEYOND_LATIN = {
    "af": "áâéèêëíîïóôöúûüý",
    "sq": "ëç",
    "az": "çəğıöşü",
    "eu": "ñü",
    "be": "абвгдеёжзійклмнопрстуўфхцчшыьэюя",
    "bs": "čćđšž",
    "bg": "абвгдежзийклмнопрстуфхцчшщъьюяѝ",
    "ca": "àèéíïòóúüçŀ",
    "hr": "čćđšž",
    "cs": "áčďéěíňóřšťúůýž",
    "da": "æøåé",
    "nl": "áàéèëïóöú",
    "en": "",
    "eo": "ĉĝĥĵŝŭ",
    "et": "äöõüšž",
    "fi": "äöåšž",
    "fr": "àâæçéèêëîïôœùûüÿ",
    "gl": "áéíóúüñ",
    "de": "äöü",
    "hu": "áéíóöőúüű",
    "is": "áæðéíóöþúý",
    "id": "",
    "ga": "áéíóú",
    "it": "àèéìíîòóùú",
    "kk": "аәбвгғдеёжзийкқлмнңоөпрстуұүфхһцчшщъыіьэюя",
    "ky": "абвгдеёжзийклмнопрстуфхцчшщъыьэюяңөү",
    "la": "āēīōū",
    "lv": "āčēģīķļņšūž",
    "lt": "ąčęėįšųūž",
    "mk": "абвгдѓежзѕијклљмнњопрстќуфхцчџшѐѝ",
    "ms": "",
    "mn": "абвгдеёжзийклмнопрстуфхцчшщъыьэюяөү",
    "no": "æøå",
    "pl": "ąćęłńóśźż",
    "pt": "áâãàçéêíóôõú",
    "ro": "ăâîșțşţ",
    "ru": "абвгдеёжзийклмнопрстуфхцчшщъыьэюя",
    "sr": "абвгдђежзијклљмнњопрстћуфхцчџшčćđšž",
    "sk": "áäčďéíĺľňóôŕšťúýž",
    "sl": "čšž",
    "es": "áéíñóúü",
    "sw": "",
    "sv": "åäö",
    "tg": "абвгғдеёжзиӣйкқлмнопрстуӯфхҳчҷшъэюя",
    "tt": "абвгдеёжзийклмнопрстуфхцчшщъыьэюяәөүҗңһ",
    "tr": "çğıöşü",
    "uk": "абвгґдеєжзиіїйклмнопрстуфхцчшщьюя",
    "uz": "ʻ",
    "vi": ("ăâđêôơưàáảãạằắẳẵặầấẩẫậèéẻẽẹềếểễệìíỉĩịòóỏõọồốổỗộờớởỡợùúủũụừứửữựỳýỷỹỵ"),
    "cy": "âêîôûŵŷáéíóúàèìòùäëïöü",
}

_ASCII_LETTERS = frozenset(string.ascii_lowercase)
_ALL_BEYOND_LATIN = frozenset("".join(_BEYOND_LATIN.values()))
_CYRILLIC_LETTERS = frozenset(
    char for char in _ALL_BEYOND_LATIN if "CYRILLIC" in unicodedata.name(char, "")
)
_LATIN_LETTERS = _ASCII_LETTERS | (_ALL_BEYOND_LATIN - _CYRILLIC_LETTERS)
# What a language may write at all, which is all a language the directory does not
# know says about itself.
_SCRIPT_LETTERS = {
    LATIN: _LATIN_LETTERS,
    CYRILLIC: _CYRILLIC_LETTERS,
    "latin+cyrillic": _LATIN_LETTERS | _CYRILLIC_LETTERS,
}


@lru_cache(maxsize=64)
def _alphabet(entry: CatalogLanguage) -> frozenset[str]:
    written = _BEYOND_LATIN.get(entry.code)
    if written is None:
        return _SCRIPT_LETTERS[entry.script]
    return frozenset(written) if entry.script == CYRILLIC else frozenset(written) | _ASCII_LETTERS


def sentence_is_source_language(
    text: str,
    language: Language,
    target: str = DEFAULT_TARGET_LANGUAGE,
) -> bool:
    """Whether a card sentence is written in the source language rather than the target.

    A card example is the front of a card, so a target-language sentence with the
    source word wedged into it teaches nothing and is rejected outright.
    """
    letters = {char for char in unicodedata.normalize("NFC", text).casefold() if char.isalpha()}
    return not (letters & (_target_letters(target) - _letters_spelled(language)))


@lru_cache(maxsize=8)
def _target_letters(target: str) -> frozenset[str]:
    """The letters a target-language sentence would be written in, or none unknown."""
    entry = catalog_language_named(target)
    if entry is None:
        logger.warning(
            "target language %r is not in the language directory, so a card sentence "
            "cannot be tested for its letters",
            target,
        )
        return frozenset()
    return _alphabet(entry)


def _letters_spelled(language: Language) -> frozenset[str]:
    """This language's own alphabet, letter by letter where the directory carries it."""
    entry = catalog_language(language.code)
    if entry is None:
        return _SCRIPT_LETTERS[language.script]
    return _alphabet(entry)


def fold_for_match(text: str, language: Language) -> str:
    """Fold a string for comparison against another spelling of the same language."""
    folded = unicodedata.normalize("NFC", text).casefold()
    if language.script != "latin+cyrillic":
        return folded
    return "".join(_SERBIAN_LATIN.get(char, char) for char in folded)


# The inverse of the fold, longest first so a digraph is not read as two letters.
_SERBIAN_CYRILLIC = sorted(
    ((latin, cyrillic) for cyrillic, latin in _SERBIAN_LATIN.items()),
    key=lambda pair: -len(pair[0]),
)


def other_script(text: str, language: Language) -> str:
    """The same wording in the language's other script, or empty where it has one.

    Serbian is written in both, and a count of occurrences is per exact string, so
    one script alone counts a fraction of what a wording is used in.
    """
    if language.script != "latin+cyrillic":
        return ""
    normalized = unicodedata.normalize("NFC", text)
    if any(char.casefold() in _SERBIAN_LATIN for char in normalized):
        return "".join(_SERBIAN_LATIN.get(char.casefold(), char) for char in normalized)
    lowered = normalized.casefold()
    for latin, cyrillic in _SERBIAN_CYRILLIC:
        lowered = lowered.replace(latin, cyrillic)
    return lowered


def letter_script(char: str) -> str | None:
    name = unicodedata.name(char, "")
    if name.startswith("LATIN "):
        return LATIN
    if name.startswith("CYRILLIC "):
        return CYRILLIC
    return None


def script_route(text: str, language: Language, target: str) -> ScriptRoute:
    """Whose input the alphabet alone says this is: the target's, the tab's, or either's.

    Whole scripts, never single letters: a keyboard for one language types another with
    its own letters, so a letter proves nothing about the language.
    """
    entry = catalog_language_named(target)
    if entry is None:
        return "shared"
    written = {script for script in map(letter_script, text) if script is not None}
    source, theirs = ALLOWED_SCRIPTS[language.script], ALLOWED_SCRIPTS[entry.script]
    # A letter the tab's language does not write is refused by its own validation, so
    # the target's reading is the only one left.
    if written & (theirs - source):
        return "target"
    if written <= source - theirs:
        return "source"
    return "shared"
