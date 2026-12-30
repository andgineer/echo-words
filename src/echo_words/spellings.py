"""Rank dictionary titles independently of the withheld answer."""

import unicodedata

from echo_words.definitions import normalize_candidate
from echo_words.languages import Language
from echo_words.scripts import fold_for_match, letter_script, other_script
from echo_words.wording import validate_word

MIN_FUZZY_LENGTH = 5
_TWO_EDITS_LENGTH = 6
_ACCENT_EDIT_LIMIT = 2


def _distance(first: str, second: str) -> int:
    # Damerau-Levenshtein, with the last row and column matching each letter
    # retained so that a transposition can overlap a second edit.
    rows = [list(range(len(second) + 1))]
    seen: dict[str, int] = {}
    for i, a in enumerate(first, start=1):
        row = [i]
        previous = 0
        for j, b in enumerate(second, start=1):
            cost = min(rows[-1][j] + 1, row[-1] + 1, rows[-1][j - 1] + (a != b))
            if previous and (prior := seen.get(b)):
                cost = min(cost, rows[prior - 1][previous - 1] + i - prior + j - previous - 1)
            if a == b:
                previous = j
            row.append(cost)
        rows.append(row)
        seen[a] = i
    return rows[-1][-1]


def _plain(text: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", text) if not unicodedata.combining(c))


def _literal(word: str, language: Language) -> str:
    # Lowercase keeps German ß distinct from ss.
    return fold_for_match(word, language) if language.code == "sr" else word.lower()


def in_script(title: str, word: str, language: Language) -> str:
    title = normalize_candidate(title)
    if not title.isalpha() or validate_word(title, language):
        return ""
    if letter_script(title[0]) == letter_script(word[0]):
        return title
    converted = other_script(title, language)
    if (
        not converted
        or validate_word(converted, language)
        or letter_script(converted[0]) != letter_script(word[0])
    ):
        return ""
    return converted.capitalize() if title[0].isupper() else converted


def rank_titles(word: str, titles: list[str], language: Language) -> list[str]:
    source = _literal(word, language)
    ranked: dict[str, tuple[int, int, str]] = {}
    for raw in titles:
        title = in_script(raw, word, language)
        candidate = _literal(title, language)
        if not title or candidate == source or candidate in ranked:
            continue
        literal = _distance(source, candidate)
        plain = _distance(_plain(source), _plain(candidate)) if language.code == "sr" else literal
        if literal == 1 or (
            language.code == "sr"
            and len(word) >= _TWO_EDITS_LENGTH
            and literal == _ACCENT_EDIT_LIMIT
            and plain <= 1
        ):
            ranked[candidate] = (plain, literal, title)
    return [title for _, _, title in sorted(ranked.values(), key=lambda item: item[:2])]
