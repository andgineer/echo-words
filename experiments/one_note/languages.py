"""The languages the bench asks about, and how two wordings are compared."""

import re
import unicodedata
from pathlib import Path

from echo_words.language_catalog import catalog_language
from echo_words.languages import Language, load_languages
from echo_words.scripts import fold_for_match

REPO = Path(__file__).resolve().parent.parent.parent

TARGET_CODE = "ru"
TARGET_NAME = "Russian"


def _as_the_editor_writes_it(code: str) -> Language:
    """A language added from the app's directory: a deck, a script, and nothing else.

    No dictionary code, no voice and no prompt hints — the editor writes none of them,
    so this is what a Cyrillic source language actually reaches the prompt as.
    """
    entry = catalog_language(code)
    if entry is None:
        raise RuntimeError(f"{code} is not in the language directory")
    return Language(code=code, name=entry.name, deck=entry.deck, script=entry.script)


LANGUAGES = {
    **load_languages(REPO / "languages.example.toml"),
    **{code: _as_the_editor_writes_it(code) for code in ("bg", "uk", "fr", "es")},
}
_WORD = re.compile(r"[^\W\d_]+(?:[-'’][^\W\d_]+)*", re.UNICODE)


def normalize(value: object, lang: str = "") -> str:
    text = " ".join(unicodedata.normalize("NFC", str(value)).casefold().split()).strip(
        " .,;:!?…",
    )
    return fold_for_match(text, LANGUAGES[lang]) if lang else text


def tokens(value: object, lang: str = "") -> list[str]:
    return [normalize(token, lang) for token in _WORD.findall(str(value))]
