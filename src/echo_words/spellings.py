"""Rank dictionary titles and words found in running text independently of the withheld answer."""

import re
import unicodedata
from dataclasses import dataclass

from rapidfuzz.distance.DamerauLevenshtein import distance

from echo_words.definitions import normalize_candidate
from echo_words.languages import Language
from echo_words.scripts import fold_for_match, letter_script, other_script
from echo_words.wording import validate_word

MIN_FUZZY_LENGTH = 5
_TWO_EDITS_LENGTH = 6
_ACCENT_EDIT_LIMIT = 2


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
        literal = distance(source, candidate)
        plain = distance(_plain(source), _plain(candidate)) if language.code == "sr" else literal
        if literal == 1 or (
            language.code == "sr"
            and len(word) >= _TWO_EDITS_LENGTH
            and literal == _ACCENT_EDIT_LIMIT
            and plain <= 1
        ):
            ranked[candidate] = (plain, literal, title)
    return [title for _, _, title in sorted(ranked.values(), key=lambda item: item[:2])]


_SEARCH_MATCH = re.compile(r'(?<!\w)<span class="searchmatch">([^<>]+)</span>(?!\w)')


@dataclass(frozen=True)
class TextMatch:
    word: str
    edition: str
    url: str
    exact: bool


def highlights(data: dict, limit: int) -> tuple[tuple[str, int], ...]:
    pages = data["query"]["search"]
    if not isinstance(pages, list) or len(pages) > limit or "warnings" in data:
        raise ValueError("invalid text search")
    found = []
    for page in pages:
        number = page.get("pageid")
        snippet = page.get("snippet")
        if (
            page.get("ns") != 0
            or type(number) is not int
            or number <= 0
            or not isinstance(snippet, str)
        ):
            continue
        for raw in _SEARCH_MATCH.findall(snippet):
            word = normalize_candidate(raw)
            if word.isalpha():
                found.append((word, number))
    return tuple(found)


def rank_matches(
    word: str,
    language: Language,
    results: dict[str, tuple[tuple[str, int], ...]],
) -> list[TextMatch]:
    # CirrusSearch can highlight distant inflections even at its narrowest fuzzy setting.
    source = _literal(word, language)
    matches: dict[str, TextMatch] = {}
    for edition, hits in results.items():
        for raw, page in hits:
            title = in_script(raw, word, language)
            if not title:
                continue
            key = _literal(title, language)
            if key in matches or distance(source, key, score_cutoff=1) > 1:
                continue
            url = f"https://{edition}.wikipedia.org/?curid={page}"
            matches[key] = TextMatch(title, edition, url, key == source)
    return sorted(matches.values(), key=lambda match: not match.exact)
