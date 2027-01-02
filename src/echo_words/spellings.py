"""Rank dictionary titles and words found in running text independently of the withheld answer."""

import re
from dataclasses import dataclass

from rapidfuzz.distance.DamerauLevenshtein import distance

from echo_words.definitions import is_word, normalize_candidate
from echo_words.languages import Language
from echo_words.scripts import letter_script, other_script
from echo_words.wording import validate_word

# Shorter words match too many titles and too much text at one edit.
MIN_FUZZY_LENGTH = 5
# Hunspell weighs likely mistakes, so it still finds the word meant behind three letters.
MIN_GUESS_LENGTH = 3


def in_script(title: str, word: str, language: Language) -> str:
    title = normalize_candidate(title)
    if not is_word(title) or validate_word(title, language):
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
    # Lowercase keeps German ß distinct from ss.
    source = word.lower()
    # Case variants can have definitions in different languages.
    found: dict[str, None] = {}
    for raw in titles:
        title = in_script(raw, word, language)
        if title and title.lower() != source:
            found[title] = None
    return sorted(found, key=lambda title: distance(source, title.lower()))


_SEARCH_MATCH = re.compile(r'(?<!\w)<span class="searchmatch">([^<>]+)</span>(?!\w)')


@dataclass(frozen=True)
class TextMatch:
    word: str
    edition: str
    url: str
    exact: bool
    position: int = 0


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
    choices: tuple[str, ...] = (),
) -> list[TextMatch]:
    source = word.lower()
    matches: dict[str, tuple[str, str, int]] = {}
    verified = [title.lower() for title in choices]
    for edition, hits in results.items():
        for raw, page in hits:
            title = in_script(raw, word, language)
            if not title:
                continue
            key = title.lower()
            if key not in verified:
                matches.setdefault(key, (title, edition, page))
    # Positions interleave the two sources without changing which words can request cards.
    ordered = sorted([*verified, *matches], key=lambda key: distance(source, key))
    ranked = []
    for position, key in enumerate(ordered):
        if key in matches:
            title, edition, page = matches[key]
            url = f"https://{edition}.wikipedia.org/?curid={page}"
            ranked.append(TextMatch(title, edition, url, key == source, position))
    return ranked
